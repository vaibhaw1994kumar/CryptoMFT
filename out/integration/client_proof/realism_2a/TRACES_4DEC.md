# Three small traces (owner's order, 4 Dec 2026, revised)

Status: EXPLORATORY. Traces 1 and 2, and trace 3's first pass, are read-only on existing runs. Trace 3 part 2 ran ONE traced replay (owner, 6 Dec: "Yes, run it") in a new VM folder, on frozen code, with monkeypatches in a run wrapper only and no source change. The four 2a funding reruns on Tokyo (`~/client_proof/realism_2a/full_funding`) were not touched. Aggregates only, with no order ids. Uncommitted: a results commit needs the owner's yes.

Inputs:
- Trace 1: the realism 2a runs `base` and `cancel_only` on Tokyo, `~/client_proof/realism_2a/full/`. Code is frozen at core 88a9a54 / outer 3b407bb. Profile v1_19, recording rec3v of 3 Dec, Bybit maker / Binance hedge, size 1.
- Raw times: the recording `~/cmft_okx_rec_20261202c/rec3v/part-*/`, in `canonical.jsonl.gz`, `trades.jsonl.gz` and `trace.jsonl.gz`.
- Traces 2 and 3: the step 11 paper-processing-clock replays, `~/client_proof/parity_diag/step11/{stageE,fresh}/paper_clock/`, and their paper runs. Session code is core 250da9c.
- Trace 3 part 2:
  - Frozen tree `~/client_proof/parity_diag/step11/code_994abc9_250da9c` (outer 994abc9 / core 250da9c; tgz sha256 OK).
  - The fresh paper run, through the mirror `~/client_proof/realism_2a/trace3_6dec/rec/`: symlinks plus one decompressed `paper_timestamps.jsonl`.
  - Output in `~/client_proof/realism_2a/trace3_6dec/`.

All times are UTC on 3 Dec 2026, given as seconds within the minute.

---

## Trace 1: cancel-time fills (3 Dec, cancel_only against base)

### 1b. The clock offset the replay applies

- **The replay applies 0 ns between exchange time and host time, on both venues.**
  - v1_19 `timing.clock` is `host_offset_ns 0`, `uncertainty_ns 0`, `source ASSUMED`.
  - `FixedOffsetAligner` computes `ets = exchange_ts + 0`. There is one value, the same for both venues.
- **The recorder's own estimate is also 0.** It uses the 0.01 quantile of (receive − exchange), with a 5 ms tolerance.
- **Measured size: an upper bound only.** Within ±10 min of the fills, min(receive − exchange) was:

  | Stream | min(receive − exchange) |
  |---|---|
  | Bybit books | 3.48 ms / 3.54 ms (the two windows) |
  | Bybit trades | about 5.8–5.9 ms |
  | Binance books | 1.61 ms / 1.69 ms |

  So host − exchange is at most about 3.5 ms for Bybit and at most about 1.6 ms for Binance. Network delay is not separable from offset in one-way data, so there is no lower bound.
- **Uncertainty used for the verdicts: 3.5 ms (Bybit).** All three fills are on Bybit.
- **Cancel arrival is not persisted in any output.** The replay draws it as request + Bybit cancel latency: mean 5.0 ms, jitter 3.23 ms, ASSUMED. The gaps below therefore use arrival ≥ request, which makes each gap a lower bound. That bound is enough for a verdict.

### 1a. Per fill

| Fill (cancel_only only) | Cancel request → arrival (host) | Filling print: exchange / receive | Gap, arrival − print exchange | Verdict |
|---|---|---|---|---|
| 09:49:29, Bybit buy 1.0 @ 65.41 | Requested at 29.032680 (sent twice) and again at 29.041986. In base the order ended at 29.035978, so arrival ≈ 29.036 | Prints @ 65.41: exchange 28.955 / 28.958 (6.2 total), wire arrival 29.042489, recorded receive 29.168420. Opposite-cross book delta: exchange 28.969, receive 29.053065 | ≥ 77.7 ms against the print; ≥ 63.7 ms against the cross delta | **RIGHT** |
| 14:51:23, Bybit sell 1.0 @ 66.38 | Requested at 23.323596 (sent twice). In base it ended at 23.325882 | Print BUY 206.7 @ 66.38: exchange 23.005, wire arrival 23.334604, recorded receive 23.413427. Queue ahead at the fill: 143.3 | ≥ 318.6 ms | **RIGHT** |
| 09:50:09, extra Bybit sell | No cancel was pending on either sell | Print exchange .656, wire arrival .662577, recorded receive .662639. The order arrived at .636487 | n/a | **Not a cancel-time fill** |

Notes:
- **09:49:29.** The fill is an opposite-cross confirmation. `trade_confirmed_cross_before` uses only prints already fed to the replay. The replay feeds events in the recorder's `trace.jsonl` arrival order, so the confirming prints came before the cross delta, which sat inside an 813 ms Bybit book backlog. There is no look-ahead.
- **Why this is a fill and not a lost race.** Both the trade and the cross happened at the exchange 64–78 ms before the cancel could have arrived. That margin is about 20× the 3.5 ms offset bound. The order should have been filled; base cancels it too early because it applies the cancel at host time.
- **14:51:23.** The print came 318 ms before the cancel request. The delay was in delivery: the recorder stamped the receive 79 ms after the wire arrival. The fill is right.
- **09:50:09 is a position effect, not cancel timing.**
  - Going in, the Bybit position was +2.0 in cancel_only against +1.0 in base. The difference comes from the 09:49:29 fill above.
  - cancel_only therefore made a second sell signal at .633152, and that order filled normally on the .656 print.
  - The link from position to signal is inferred from the position and the signal rows. No per-decision trace was read.
- **Code observation (no change made).** A second cancel request for the same order overwrites `pending_cancels[target]` with the later effective time. At 09:49:29 the third request (29.041986) would push the effective cancel later. That doesn't change the verdict: the print and the cross came before even the first request.

**Trace 1 verdict: both cancel-time fills RIGHT (gaps ≥ 63.7 ms and ≥ 318.6 ms against a ≤ 3.5 ms offset bound). The extra sell at 09:50:09 is not a cancel-time fill: it follows from the larger position after the 09:49:29 fill.**

---

## Trace 2: replay-only signals at 2,962.5 s (stage E)

The run read is the existing step 11 paper-clock replay, `~/client_proof/parity_diag/step11/stageE/paper_clock/`. T0 = 1796320415.9185586 (17:53:35.919).

**The two signals are still there**, at 2,962.487 s and 2,962.544 s.
- Both are pair-close quotes (`close_trigger: "edge"`, close_pairs reduce-only quote): buy Binance 67.45 / sell Bybit 67.49, 1.72 bps.
- **Not processing delay.** Paper processed the same Bybit book event (receive 2,962.4831 s) at 2,962.487 s, a lag of 3.9 ms. With the paper clock, the replay saw the same book at the same time.

**The input that differs is the session's flattening flag.**
- Paper wrote `FLATTEN_STARTED` at 2,944.096 s (18:42:40.015). That is its run-length bound, `paper_live._stop_steps` → `session.enter_flatten`, with `exit_intents 0`.
- From then on, `session.on_event` skips every strategy without `force_exit`: `if self.flattening and not hasattr(strategy, "force_exit"): continue`. The arb strategy has no `force_exit`, so paper never evaluated it after 2,944.096 s.
- The replay has no run-length flatten, so it kept evaluating and made the two close signals.

**Correction.** Row 75 of `e_paper_parity/diagnosis/PARITY_DIAGNOSIS.md` calls this a "paper backlog burst". That is wrong: the cause is paper's run-length flatten. PARITY_DIAGNOSIS.md itself was not edited (read-only order).

**Trace 2 verdict: still there. Cause found: paper's run-length flatten (FLATTEN_STARTED at 2,944.096 s) stops arb evaluation in paper. The books and timing are identical at that event. The item is a parity-harness difference, not a simulator one.**

---

## Trace 3: extra evaluations, fresh hour, paper-processing clock

The runs are the step 11 fresh replay (`step11/fresh/paper_clock/`) and the paper run `step9/paper_fresh/`. The first event is at 22:25:38.960 (t = 0), paper's flatten at t = 3,579.201 s (23:25:18.161), and the last event at t = 3,599.824 s.

Evaluations: replay 164,070, paper 163,024, **difference 1,046**.

### First pass (4 Dec, from existing outputs only): superseded by part 2 below

The first pass found that 1,034 events come after paper's run-length flatten. It left 12 net events before the flatten: 5 credited to paper-only feed-health time and 7 UNEXPLAINED (needs per-event flags). Part 2 traces every event and replaces that split:
- The 1,034 stands, now traced rather than inferred.
- The 5 are feed-health recovery timing at the end of silence episodes. They are not the 1,476 s Bybit episode, which none of them fall in.
- The 7 are 1 live clock-offset stop plus 6 own-lag events, net.

### Trace 3, part 2: the traced replay (owner, 6 Dec: "Yes, run it")

#### Reuse note (written before any code)

**EXISTS** (searched `out/integration/client_proof/e_paper_parity/diagnosis/` and grepped the core for the gate counters):
- `step10/step10_traced_clock_on.py`: a run wrapper that traces the replay per event with monkeypatches only and no source change. It patches `TradingSession.on_event`, `BookIntegrityGate.allow`, `TradingSession._feed_health_blocks`, `TradingSession._new_quote_stop`, `ArbSessionStrategy.evaluate` and `CrossVenueEligibilityPolicy.evaluate`. It records only paper's decision events and three time windows, on the stage E recording, with `session_monotonic_clock`.
- `step11/step11_paper_clock.py`: the run wrapper whose replay is the one being explained. It holds the settings: v1_19, dataset none, paper's overrides, `session_paper_processing_clock=true`.
- `step3b_count_gates_eligibility_replay.py`: counts only, with no per-event rows.
- Core (frozen 250da9c), the rules that decide per event:
  - `session.on_event`, whose check order is: time-integrity block, non-book, gate, flattening, breaker, margin, dust, `_feed_health_blocks`, limits, then `strategy.evaluate`;
  - `feed_health.FeedHealthMonitor` (`observe`, `tick`, `worst`);
  - `ArbSessionStrategy.evaluate`, which runs eligibility, then the entry gate, then floats, before the counted inner `ArbStrategy.evaluate`.
- Paper's side: paper's own records, read as they are:
  - `paper_timestamps` EVENT rows: each book event's processed time;
  - `structured_logs` FEED_HEALTH_STATE, FEED_CONTROL_STATE_TRANSITION, TIME_INTEGRITY_BLOCK and LIMIT_STATE rows;
  - FLATTEN_STARTED.

**CHANGE:** none. The step 10 and step 11 wrappers are the record of runs already made, so they stay as they are. No source module changes.

**NEW** (run wrappers in `out/`, not source; no class; owner's yes for the run: 6 Dec):
- `trace3/trace3_traced_replay.py`: step 11's exact `session_main` call, with step 10's patch points extended to every book event. Per event it records the first check that stopped it, or `evaluated`. Why new: neither existing wrapper covers every event with these settings. The patch functions follow step 10's; they aren't imported, because step 10's wrapper runs its replay when imported.
- `trace3/trace3_paper_side.py`: rebuilds paper's per-event decision from paper's own records, using the same check order. It is accepted only if it reproduces paper's own counters exactly: evaluations 163,024, feed health 3,643, own lag 911, limits 1. Why new: paper writes no per-event decision record. It writes only the state changes these rows come from.
  - *Outcome (added after the run):* exact for the gate, time integrity, limits and flatten. Not exact for own lag, feed health and reached: +8 / −2 / −6, from the unrecorded session clock, bracketed under Checks.
- Both run on the Tokyo VM in a new folder, `~/client_proof/realism_2a/trace3_6dec/`. They use the frozen tree `~/client_proof/parity_diag/step11/code_994abc9_250da9c` read-only (`PYTHONDONTWRITEBYTECODE=1`), and read the paper run read-only.

#### What ran

- **Where:** Tokyo VM, new folder `~/client_proof/realism_2a/trace3_6dec/`. Frozen tree `code_994abc9_250da9c` (its tgz checks against its sha256: OK), `~/cmft/venv` Python. Wall time 189.5 s.
- **Input mirror.** The paper run's files were gzipped on 4 Dec, after step 11 ran. The replay's paper clock needs a plain `paper/paper_timestamps.jsonl`. So the run reads a mirror, `trace3_6dec/rec/`: symlinks to the untouched paper run, plus a decompressed copy of that one file (170,193 rows). The paper run itself was not changed.
- **Output:**
  - On the VM: one row per book event (event id, venue, receive time, session clock, reason), in `run/replay_per_event.tsv.gz` and `paper_side/paper_per_event.tsv.gz`. These hold market-data event ids only, with no orders.
  - Here: the aggregates `trace3/replay_trace_summary.json`, `trace3/paper_side_summary.json` and `trace3/join_summary.json`.

#### Checks

| Check | Result |
|---|---|
| The traced replay reproduces step 11: evaluations, signals, orders, fills, rejects | **PASS**: 164,070 / 3 / 5 / 0. Rejects match exactly (no_edge 163,872, cross_venue_skew 360, maker_limit 14, tick_rounding_joined_touch 3, participation 1, participation_size_capped 1). The patches changed nothing |
| The replay's per-event reasons account for every book event, and each equals its own counter | **PASS**: 170,113 = evaluated 164,070 + feed health 4,042 + gate 1,055 + own lag 921 + time integrity 25. Every inner evaluation (164,070) happened inside a book event |
| Event ids and clocks join | All 170,113 events are in both runs. The replay's session clock equals paper's processed stamp on every event |
| Paper rebuild against paper's own counters, at paper's processed stamp ("lo") | **Exact:** gate 1,475 with 38 suspensions after start-up (paper 38), time integrity 25, limits 1, flatten 1,034. **Not exact:** own lag 903 (paper 911), feed health 3,645 (paper 3,643), reached the strategy 163,030 (paper evaluated 163,024). Paper has no gate or flatten counter. Its counters (evaluations 163,024, own lag 911, feed health 3,643, limits 1, time integrity 25), plus the rebuilt gate + flatten (2,509), add up to exactly 170,113. So no event that reached the strategy was skipped before the counted evaluation. Paper's 3 extra alignment calls (163,027) are then the OMS's re-checks at its 3 dispatches |
| Cause of that residual (8 own lag, −2 feed health, −6 reached) | Paper's session reads its clock after the feeder's work: frame time p50 0.99 ms, p99 3.2 ms. That is later than the processed stamp the replay uses, and the actual reading is not recorded. Rebuilt at both ends (the stamp, and just before the next event's stamp), 1,353 events change reason. The residual must lie among them. No rule was tuned to the counters |
| One reading corrected while rebuilding (not a fit) | The live feed service stamps a gate row with the **receive** time of the event that moved the gate: 93 of the 114 rows equal an event's receive time exactly. So those rows are applied at that event. Read by time, they had given 1,514 gated events and 36 suspensions |

#### The table (every book event of the fresh hour)

| | Replay evaluated | Replay not evaluated | Total |
|---|---|---|---|
| **Paper evaluated** | 163,022–163,024 | **0–2** | 163,024 |
| **Paper not evaluated** | **1,046–1,048** | 6,041–6,043 | 7,089 |
| **Total** | 164,070 | 6,043 | 170,113 |

Paper-not/replay-yes minus paper-yes/replay-not = **1,046 exactly** in every case. The ranges are the boundary events above. The counters fix how many of them move, but paper did not record which ones.

**Paper not evaluated, replay evaluated (1,046–1,048):**

| Paper's blocking reason | Events | What happened |
|---|---|---|
| Run-length flatten | **1,034** (exact) | From t = 3,579.201 s, paper's `FLATTEN_STARTED` sets `session.flattening`. The arb strategy has no `force_exit`, so it is skipped. The replay has no run-length flatten. This is the same cause as trace 2 |
| Own lag | **6–8** | Paper's session clock put the event's processing lag over 100 ms. The replay decides on paper's processed stamp, which was under 100 ms. Which events is not recorded: 6 of the 1,260 candidates had a lag above 99 ms at the stamp |
| Feed health | **3–5** (5 at the stamp) | All 5 come at the end of a book-silence episode: t = 1,179.3 s and 1,850.3 s (Binance DEGRADED), 1,441.2 s (Bybit), 2,648.9 s and 3,475.6 s (Binance UNSAFE). The replay recovered the feed at that very event. Paper's recovery row is stamped 0.1–32.5 ms after the event. The 2-second recovery rule is the same in both, but it is read on different clocks: paper uses its live clock and idle ticker; the replay uses paper's processed stamps, with no idle ticker before the 4 Dec recordings |
| Limits | **1** (exact) | At t = 1,730.02 s, paper's live clock-offset check stopped new quotes for 13 ms (LIMIT_STATE ACTIVE at 1,730.007 s, CLEARED at 1,730.021 s; "offset above 5.00 ms"). The replay has no live clock measurement, so it never stops on it. This is a live-only input |

**Paper evaluated, replay not (0–2):** possible only for a feed-health boundary event in the "neither" group that paper evaluated at its later clock while the replay's feed health still blocked it. At paper's stamp, the count is 0.

**Neither evaluated (6,041–6,043), reasons side by side at the stamp:**
- feed health / feed health: 3,640;
- gate / gate: 1,055;
- own lag / own lag: 903;
- **paper gate / replay feed health: 402**;
- **paper gate / replay own lag: 18**;
- time integrity / time integrity: 25.

On 420 events, paper's live gate is closed (stale-book rule on the service's ages) while the replay's gate is open, but the replay's feed-health or own-lag check blocks those same events. The reason differs; whether the event was evaluated does not. This is why the replay's feed-health count (4,042) is higher than paper's (3,643) even though the replay evaluates more.

**Observation, no change made:** the replay's paper-processing clock uses paper's `processed_ts_ns`, which is stamped before the feeder's work. Paper's session decides on a clock read after it. That gap explains every pre-flatten event except the limits stop: 11 of the 12 net. Whether to stamp a second time at the session call is a design choice for the owner.

**Trace 3 verdict (exact, with a stated boundary): 1,046 = 1,034 run-length flatten + 1 live clock-offset stop + 11 clock-read events, counted as own lag (6–8) + feed-health recovery (3–5) − paper-evaluated/replay-not (0–2). Those three always net to 11, so the total is 1,046 in every case. The 1,441.174 s feed-health event's recovery row is stamped 0.115 ms after the event, well inside paper's frame time (p50 ≈ 1 ms), so paper LIKELY evaluated it, and paper-yes/replay-not is LIKELY 0–1. Paper never evaluated an event the replay skipped, except possibly 2 boundary events. The own-lag and feed-health items come from paper's session clock, which reads 0.1–3 ms after the stamp the replay uses. Which individual boundary events moved is not recorded; the counters fix how many.**

---

## What was and wasn't done

- **Done:**
  - Traces 1 and 2, and the first pass of trace 3: read-only extraction from existing run outputs, the recording and frozen code.
  - Trace 3 part 2: one traced replay run on the Tokyo VM. The owner's yes came directly in this session on 6 Dec ("Yes, run it"), after the coordinator's hold of 4 Dec. It ran in a new folder, on frozen code, with monkeypatches in the wrapper only, read-only on the paper run (inputs through a symlink mirror plus one decompressed copy).
- **Not done:**
  - No source code edit, and no profile change.
  - PARITY_DIAGNOSIS.md was not edited; its row 75 is corrected only here.
  - Nothing committed or pushed.
  - G0, tests and identity were not run: no code changed.
- **Cleanup:**
  - My helper scripts in Tokyo `/tmp` (`*_trace4dec.py`) were removed.
  - `~/client_proof/realism_2a/trace3_6dec/` stays on the VM, 58 MB in all (VM disk 78% used): the run (6.2 MB), the paper-side rows (6.1 MB) and the input mirror (46 MB: one decompressed 170,193-row file, the rest symlinks). It can be moved or deleted on the owner's word.

## Added in this order

- New files:
  - `trace3/trace3_traced_replay.py`: a run wrapper. It traces step 11's fresh-hour replay per book event; no existing wrapper covered every event with these settings.
  - `trace3/trace3_paper_side.py`: an analysis script. It rebuilds paper's per-event decision from its own records and joins it with the replay; paper writes no per-event decision record.
  - Both are run wrappers in `out/`, not source. The step 10 and step 11 wrappers were left unchanged as the record of their runs.
- New classes: none.
- New functions: only inside those two wrappers.
  - `on_event`, `allow`, `observe` and `_now`: monkeypatches with step 10's patch points. Step 10's wrapper runs its replay when imported, so it can't be reused.
  - `_snap`, `_arb`: per-event counter snapshot.
  - `rebuild`: paper's check order at a given clock.
  - No source function added.
