# Replay clock: measure before deciding (order 6 Dec)

Read only. No replay was run, no code was changed, and nothing was written on the VM. The readers were piped over ssh to Tokyo's system python.

## Reuse note

The search was done before the reader was written; this note itself was written after it (stated).

- **Searched:** grep for `out_of_order`, `inversion`, `backwards`, `regression` and `future_book_timestamp` in core, `new_backtest` and the earlier diagnosis.
- **EXISTS:**
  - `quality_preflight.scan_venue_day_checks` counts `timestamps_backwards_receive`, but per venue-day on the dataset loader, not in a recorded session's arrival order across venues.
  - `orderbook.stats.out_of_order` counts sequence order within one book, not receive time.
  - `session_replay.RecordingQuality` has no order counter.
  - `session_monotonic_clock_regressions` (outer c68e4c3) gives exactly this count, but only from a replay with the switch ON.
  - The 4 Dec diagnosis script `delivery_order_vs_receive_order.py` worked on the stage E paper recording only.
- **CHANGE:** none.
- **NEW:** `ooo_count.py`, a results reader in `out/`. It holds no logic a run uses.

## Step 1 and 3: out-of-order events per recording

**Definition.**
- Order: the replay's own order (`session_replay.iter_recorded_events`): parts in name order, then each part's `trace.jsonl` in arrival order.
- Events: book events (CANONICAL) and prints (TRADE). Derivative frames are skipped, because they do not move the replay's clock.
- Out of order: an event whose `receive_ts_ns` is earlier than the latest receive time already seen. The count against all venues is what `session_monotonic_clock_regressions` would report.

**Checks.**
- On every 50th part, each trace row's receive time equals that of the canonical or trades row it points to: 0 mismatches in 446,530 rows.
- Each recording's event totals equal those of an existing full-day replay of it:
  - 29 Oct: 4,923,657.
  - recd4: 6,601,028.
  - rec3v, Binance and Bybit: 3,991,638 books and 5,115,580 prints. The replay ran on two venues; OKX is counted here as well.

| Recording | Events (book + print) | Out of order vs all venues | Share | vs same venue | How far back (ms): p50 / p99 / max |
|---|---|---|---|---|---|
| 29 Oct (`e9b81728…`, Binance + Bybit, 14.05 h) | 4,923,657 | **3** | **0.0001%** | 0 | 3.4 / 4.3 / 4.3 |
| 3 Dec recd4 (Binance + Bybit, 12.25 h) | 6,601,028 | **223,518** | **3.39%** | 91,111 (1.38%) | 0.8 / 79 / 601 |
| 3 Dec rec3v (Binance + Bybit + OKX, 22.41 h) | 10,478,442 | **525,216** | **5.01%** | 262,455 (2.50%) | 2.8 / 179 / 905 |

By kind. Prints are never out of order, in any recording; only book events are.

| Recording | Binance books | Bybit books | OKX books |
|---|---|---|---|
| 29 Oct | 3 of 479,743 (0.0006%) | 0 of 1,711,854 | n/a |
| recd4 | 34,381 of 426,127 (8.07%) | 189,137 of 2,038,676 (9.28%) | n/a |
| rec3v | 71,698 of 771,156 (9.30%) | 376,730 of 3,220,482 (11.70%) | 76,788 of 792,133 (9.69%) |

- **Same venue.** Many out-of-order books are late against a print of the SAME venue: recd4 Binance 33,216 of 34,381; rec3v Binance 67,966 of 71,698.
  - In those cases the book frame was stamped at receipt, but it reached the trace after prints that were stamped later.
  - So on 3 Dec the trace order is not the receive order for books.
- **Not proven.** The rec3v maximum (905 ms back) is close to the recorder's rotation block (median 754 ms, max 1,060 ms; PART9_FOLLOWUP item 4). Whether most out-of-order books fall right after a rotation was NOT measured.

**ESTIMATE of the refusal exposure.**
- This is not the replay's count. It is the number of book events at which another venue's last book has a later receive time than "now". That is the `alignment.py` condition `age < 0` → `future_book_timestamp`, if the strategy evaluated there.
- Other gates can stop an evaluation first (time-integrity block, feed health, book state).

| Recording | Book events exposed | Share of book events | By venue |
|---|---|---|---|
| 29 Oct | 2 | 0.0001% | Binance 2 |
| recd4 | 44,290 | 1.80% | Binance 1,165, Bybit 43,125 |
| rec3v (three venues) | 193,228 | 4.04% | Binance 14,205, Bybit 161,747, OKX 17,276 |

## Step 2: eligibility refusals by reason in an existing full-day replay

**Not kept.**
- The strategy counts eligibility refusals (`arb_strategy.eligibility_blocked`), but no run output writes the counter, and the reasons are not recorded.
- The stage E figure (7,194 `future_book_timestamp`) came from a one-off traced replay (`e_paper_parity/diagnosis/step3b_count_gates_eligibility_replay.py`), not from a run's outputs.
- None of the three runs below had the clock switch ON (no `session_monotonic_clock` note).

What the runs do keep, for context: v1_20, all switches as profiled.

| Run | Evaluations | Signals | Strategy rejects (top) | TIME_INTEGRITY_BLOCK ledger events |
|---|---|---|---|---|
| 29 Oct, `sim_integrity_30nov/own1_paper/measure/own1-off` (204.1 SOL) | 2,099,136 | 109 | no_edge 2,596,513; cross_venue_skew 42,066; clip_too_small 12,914; hole_beyond_size 10,227; maker_limit 5,371; funding_window 2,897 | 46,614 |
| rec3v, `hole_cost/vm_out/runs/cache_off` (two venues) | 3,088,059 | 75 | no_edge 3,685,956; cross_venue_skew 5,586; funding_window 4,292; maker_limit 224; inventory 204 | 134,490 |
| recd4, Tokyo `~/cmft_ems_20261204/out_v120_recd4` (1 SOL) | 2,053,903 | 80 | no_edge 3,149,716; funding_window 3,517; cross_venue_skew 1,850; maker_limit 1,035; inventory 397 | 93,150 |

The time-integrity block is a different gate (the time monitor's latency flags), not the eligibility refusal.

## Step 4: for the owner

- **29 Oct: near zero** (3 events, 0.0001%). The switch would be a parity tool there.
- **3 Dec: material** (recd4 3.39%, rec3v 5.01% of events; about 2–4% of book events exposed to the refusal).
- Per the order, the next step is one before-and-after run on 3 Dec with `session_monotonic_clock`. Then the owner decides about the candidate.
- **User 6 Dec: "Yes, on recd4". RUNNING** on Tokyo `~/cmft_clock_20261206T065527` (launched 06:58 UTC; on 4 Dec one arm took about 5.4 h).
  - Code: frozen committed heads outer 0f2d3a7 / core f795d18 (`before_after/HEADS.txt`, package sha256 checked on the VM).
  - Arms: v1_20 as committed, with the 4 Dec step 7 arguments (two venues, dataset none, recording-quality report). `clock_off` as profiled; `clock_on` with `--set session_monotonic_clock=true`. Both in parallel.
  - v1_20 as committed does NOT yet hold another session's uncommitted 6 Dec additions (`oms.unwind_maker_venue_first`, `operations.persist_stops`; owner "Yes, add both"). The first can change a replay where an entry plan unwinds. Both arms share this, so the clock comparison stands.
  - **Result: DONE 6 Dec 12:03 UTC.** Both arms rc 0, the same events (2,464,803 books, 4,136,225 prints). The run folders stay local, in `before_after/runs/`, and are not committed.

### Step 4 result: the clock changes the day

**Labels:** EXPLORATORY. v1_20, recd4 3 Dec 05:42–17:57 UTC (12.2 h), two venues, profile size, profile fees, singapore latency. **No funding files**, so funding is not in the P&L.

**Check:** the on arm counts **223,518** `session_monotonic_clock_regressions`, exactly the step 1 count for recd4.

| | clock off (as profiled) | clock on (`session_monotonic_clock`) |
|---|---|---|
| Strategy evaluations | 2,053,903 | 1,757,180 (the trip blocked the rest) |
| Signals (rows) | 76 | 132 |
| Orders: maker / hedge | 119 / 24 | 200 / 46 |
| Fills: BYBIT / BINANCE | 22 / 22 | 43 / 42 |
| Hedges not filled (all zero-fill, cancelled) | 2 (both 15:15:28) | 4 (10:00:39, 15:15:28, 15:34:30 ×2) |
| **Breaker** | OK | **TRIPPED 15:34:30 UTC** (failure rate 3/20 = 15% > 5%); 471,327 signals blocked after it |
| Pairs / mean pair net | 22 / +3.53 bps | 43 (39 with a net) / +1.16 bps |
| Pair net, USDT | +0.166 | +0.027 |
| Equity at book mids, end | +0.155 USDT | −0.009 USDT |
| Position at end | BYBIT +1.0 / BINANCE −1.0 (flat net) | flat |

**On the common span** (fills before the 15:34:30 trip):
- Clock off: 21 pairs, +3.35 bps, +0.114 USDT.
- Clock on: 39 pairs with a net, +1.16 bps, +0.027 USDT.
- **Clock on found more signals in every hour before the trip:** 132 against 59 in all, about 2.2 times (for example 10:00–11:00 UTC: 15 against 3; 12:00–13:00: 7 against 6). With the clock off, an out-of-order book is refused as `future_book_timestamp` and never evaluated. With it on, the book is evaluated at the latest receive time seen, as paper's wall clock does.

**Recorder rotations on recd4** (same readers as rec3v: `sor_desk_5dec/part9_followup/rotation_stall.py` and `hedge_by_rotation.py`, unchanged):
- **recd4's recorder also stalls at each part rotation:** the largest receive gap in the 2 s after a rotation has a median of 451 ms (p90 501, max 690), 2.5% of the 12.2 h. rec3v's median was 754 ms.
- Signals are not concentrated after rotations: 124 of the on arm's 132 came 2 s or more after one.
- **Maker fills are:**
  - 10 of the on arm's 39 netted pairs were filled within 1 s after a rotation (6.5% of the time) and averaged **−2.11 bps** (−0.062 USDT). The other 29 averaged +2.29 bps.
  - The off arm has no fill in that second.
  - Its hedges there all filled. The four missed hedges were all 2 s or more after a rotation.
- **Not measured:** whether the out-of-order events themselves cluster after rotations. That needs a trace pass with rotation times.

**What it means (for the owner):**
- **The switch is not a parity detail on 3 Dec.** It doubles the trading and trips the breaker. Without the trip, the on arm would have traded the last 2.4 h of the recording too.
- **Which clock is closer to live is not shown by this run.** Paper's clock never goes back, so `on` is the paper-like rule. But the extra trading includes fills in the stall right after a rotation, a recorder artifact that lost money here.
- **The step 5 fill-parity paper hour** (6 Dec 16:53 UTC, a busy host): clock ON matched all 16 of paper's signals, clock OFF 14. Both matched 2 of 4 fills, the same 2, and differed from paper only on the hedge price, through paper's own processing delay. See step 5.
- **v1_20 is unchanged.** The switch stays OFF. Whether it goes into the candidate is the owner's decision.
- **Owner, 6 Dec: "Wait for parity".** The candidate decision waits for the step 5 fill-parity result. Until then the switch stays OFF in v1_20.

## Step 5: fill parity

At first NOT RUN (started 16:53 UTC, see below). The order asks for a quiet host. On 6 Dec Tokyo is running:
- the two funding-rerun arms (until about 15:30 UTC);
- the OWN-1 fix A arms;
- another session's sweep.

Singapore has 2 CPUs and a recorder. The 4 Dec owner note "wait for more disk" also stands: Tokyo now has about 11 GB free, and a paper hour takes about 1.4–2.2 GB.

**User 6 Dec: "Start the fill-parity paper hour after funding reruns".**

Reuse note (written BEFORE the change):
- **EXISTS:**
  - `batch_backtest parity` (`parity_main`): the paper hour on the live public feeds (queue simulator, no key, no order), its own replay, and `parity_report`.
  - Paper writes TRADE and TICK rows into `paper_timestamps.jsonl` unconditionally (core c1f7741, 50d6035).
  - The switch `session_paper_processing_clock` (outer 994abc9).
  - `e_paper_parity/diagnosis/step11/step11_paper_clock.py`: the replay of a paper recording on paper's processing times with paper's settings, the parity report, and fills matched within 1 s on venue, side, quantity and price.
- **CHANGE:** `step11_paper_clock.py` gets two optional arguments; without them it runs exactly as before:
  - `--profile NAME` (default `perp_perp_maker_taker_v1_19`);
  - `--rpi-from-profile`: drop its `rpi_flag_any_case=false`. That override matched paper recordings made before the RPI fix (outer 7dbbf5f); a paper run made after it applies the profile's value.
- **NEW:** none. The VM run script is a short-lived wrapper.

Run (armed 6 Dec 07:54 UTC):
- Tokyo `~/cmft_fillparity_20261206T074547`; script `fill_parity/run_fill_parity.sh`.
- Code: frozen committed heads outer baa9527 / core a7d630a, plus the extended `step11_paper_clock.py`; sha256 checked on the VM.
- v1_20 as committed then: it now includes the other session's `oms.unwind_maker_venue_first` and `operations.persist_stops`.
- Sequence:
  1. wait for both funding-rerun arms;
  2. wait for a quiet host: 1-minute load < 3.0 on 3 checks 60 s apart; give up after 6 h with NOT_QUIET and run nothing;
  3. `batch_backtest parity perp_perp_maker_taker_v1_20 --minutes 60`;
  4. `step11_paper_clock.py --profile perp_perp_maker_taker_v1_20 --rpi-from-profile`.
- The host load during the run is logged every minute. Disk guard: stop below 4 GB free.

Smoke tests (2 minutes each, the same package):
- **Mac:** both steps rc 0, but the Mac's network timed out repeatedly to Bybit and Binance, and only 1 TICK row was written. The ticker awaits the venue clock probe, which hit those timeouts; chrony on the Mac is also broken (missing library).
- **Tokyo:** rc 0; 2,231 TICK rows over 120 s (one every ~54 ms), 3,822 TRADE rows, 5,948 EVENT rows; 0 reconnect storms.
- **Not fixed, a note for the owner:** the clock probe runs inside paper's ticker loop, so a slow venue answer delays the timers for its duration. Not measured on Tokyo.

**Added after the step 4 result (owner 6 Dec: "Wait for parity"): both clock arms matched against the paper hour.** As launched, step 5 matched paper only against the paper-processing-clock replay. That cannot say whether clock off or clock on is closer to paper.

Reuse note (written before the wrapper):
- **EXISTS:**
  - `batch_backtest parity --from-recording DIR`: replays an existing paper session with the profile plus `--set` overrides, and writes `replay/` and `parity_report.json`.
  - The as-profiled replay (clock off), which the paper-hour command already writes to `run/replay`.
  - `step11_paper_clock.py RUN DATE OUT [CLOCK_ON_DIR]`: matches paper's fills within 1 s on venue, side, quantity and price, against its paper-clock replay and one more replay folder. In its output that folder is named `clock_on_step9`, whatever it holds.
- **CHANGE:** none.
- **NEW:** one `out/` run wrapper, `fill_parity/run_clock_arms.sh`, with no logic. It waits for the paper hour's `done.txt` and stops if `NOT_QUIET` is set. Then it runs:
  1. `parity --from-recording run/live/a2 --set session_monotonic_clock=true --case monotonic_clock_on`, into `clockon/`;
  2. `step11` with that replay, into `match_on/`;
  3. `step11` with `run/replay` (clock off), into `match_off/`.

  It uses the date the paper hour started on, from `host_at_start.txt`, and the same frozen package and disk guard. These replays need no quiet host: a replay's result does not depend on host load.

- **Smoke test** on this morning's 2-minute Tokyo recording: all three steps rc 0. The clock-on replay counted 158 reversals; the clock-off match has no clock note. Paper and every replay had 0 signals in 2 minutes, so this checks the plumbing only.
- **Launched** next to the waiting paper hour (Tokyo, the same folder, 6 Dec ~13:10 UTC). It writes `arms_done.txt` when finished.
- **Caveat:** one paper hour may hold few fills (3 Dec had 85 in 12 h, and paper runs at `max_position_base` 1.0). A small count can rank the two clocks only weakly.

**User 6 Dec: "accelerate, start the paper hour without waiting".** The quiet-host rule is waived.
- **CHANGE:** `run_fill_parity.sh` gets an optional `--now`, which skips steps 1–2. Without it, the script runs as before. The version that was waiting is kept on the VM as `run_fill_parity.sh.waiting_version`.
- **NEW:** none.
- I stopped my own waiting wrapper (pid 1095203) and started `./run_fill_parity.sh --now` at 16:53:53 UTC, in the same folder. The clock-arms wrapper still waits for its `done.txt`.
- **Host at start:** 1-minute load 5.00 on 8 CPUs. That load came from:
  - my funding-rerun arm (`dyn_cap`, about one core, nice 0);
  - another session's four sweep processes (nice 10, about 0.6 core each).

  Disk: 13 GB free. The load is logged every minute in `load_during.txt`.
- The feeds were writing within a minute.
- **What this costs:** paper's processing times may be slower than on a quiet host. Paper fills are matched against replays fed with the same recorded events, and a replay's result does not depend on host load. Any paper-side delay therefore shows up as a parity gap. Read a gap together with the hour's TICK gaps (`tick_gaps.py` on `paper_timestamps.jsonl`) before blaming either clock.

Result: DONE (6 Dec 16:53–18:44 UTC, Tokyo; EXPLORATORY; v1_20, two venues, SOLUSDT, `max_position_base` 1.0, paper on live public feeds with the queue simulator, no key, no order sent).

| Replay of the paper hour | Signals | Paper signals matched within 1 s | Orders | Fills | Paper fills matched within 1 s on venue, side, size and price |
|---|---|---|---|---|---|
| **Paper** (the reference) | 16 | n/a | 34 | 4 | n/a |
| Replay on paper's processing times | 16 | 16 | 34 | 4 | **4 of 4** |
| **Clock ON** (`session_monotonic_clock`, receive times) | 16 | **16** | 34 | 4 | **2 of 4** |
| **Clock OFF** (v1_20 as profiled, receive times) | 14 | **14** (15 within 30 s) | 30 | 4 | **2 of 4** |

- The clock-on replay counted 3,582 out-of-order events in the hour, each evaluated at the latest receive time.
- **Signals and orders:** clock ON matches paper exactly. Clock OFF misses 2 of paper's 16 signals and places 4 fewer orders. The 2 missed signals led to no fill in paper.
- **Fills:** the clock setting makes no difference here. Both arms have the same four fills at the same times:
  - the two Bybit maker fills match paper exactly;
  - the two Binance hedge sells are 3 cents worse than paper's (62.09 vs 62.12 and 61.92 vs 61.95, about 4.8 bps).
- **Why the hedges differ:** in the 200 ms before each hedge, paper was handling events up to 124 ms and 151 ms after it received them (the hour's median was 1.3 ms). Paper therefore priced each hedge on an older Binance book. The replays use receive times, saw the newer and lower bid, and sold lower. The replay on paper's processing times reproduces paper's prices exactly. This is a paper-side delay that happened to favour paper, not an effect of the clock rule.
- **Host:** Tokyo's load during the hour had a median of 8.4 on 8 CPUs (min 5.0, max 9.7); the quiet-host rule was waived. Paper's event processing lag was p50 1.3 ms, p99 24.8 ms, p99.9 115 ms, max 2,449 ms. The idle-timer gap was p50 51.5 ms, p99 88 ms, max 2,579 ms. The 13 venue clock probes spanned timer gaps of 351–1,520 ms, which fits the probe-delay note below.
- **Limits:** one hour, 16 signals and 4 fills. This ranks the clocks on signals (16 vs 14 of 16), not on fills (2 vs 2 of 4).
- **What it means for the decision:**
  - On the one measure that differs, clock ON is closer to paper.
  - Step 4's warning still stands. On 3 Dec (recd4) clock ON doubled the trading and tripped the breaker, and its extra fills came in the stall right after recorder rotations. That stall is a recording artifact that paper does not have.
  - v1_20 is unchanged; the switch stays OFF until the owner decides.
- Files: `fill_parity/results/`: the three step 11 match files, status, host and load logs. The two parity reports carry simulated order ids and stay local, uncommitted.

## Owner decision (7 Dec): "Turn it on"

`session_monotonic_clock` goes ON in v1_20, the CANDIDATE.

Reuse note (written BEFORE the change):
- **EXISTS:**
  - The switch `session_monotonic_clock` (`backtester.py` config field, `profiles.py` switch list, `session_replay.py` clock): built 4 Dec, OFF in every profile.
  - A paper session already accepts it as a replay-only setting and lists it as not applied (`session_replay.live_paper_setup`, `replay_only_settings`). So v1_20 still starts paper and testnet; paper's own clock is the wall clock, which never goes back.
  - `step11_paper_clock.py` turns on `session_paper_processing_clock` over the profile. The session refuses both clocks at once ("two clocks for the same session: set one").
- **CHANGE:**
  - `profiles/perp_perp_maker_taker_v1_20.yaml`: `session_monotonic_clock: true`, with a header line.
  - `step11_paper_clock.py`: its override list also sets `session_monotonic_clock=false`, so its paper-time replay still runs on v1_20. That is the default for every other profile, so their runs are unchanged.
- **NEW:** none.
- **Owner, 7 Dec: "Turn it on in v1_21 and v1_22 too".** The same line goes into both TEST profiles, so each stays "v1_20 plus". v1_18 and v1_19 are unchanged.
- **Tests:** two pinned the candidate's settings:
  - `test_single_candidate`: the list of replay-only settings paper does not apply now names the clock.
  - `test_feed_health`: compares v1_20 with v1_21; it passes again once both carry the clock.

What it changes: v1_20 replays of recordings with cross-venue arrival inversions. Measured so far:
- 3 Dec (recd4, step 4): trading doubled, the breaker tripped, and pair net fell. Its extra fills came right after recorder rotations.
- The 6 Dec paper hour (step 5): 16 of 16 paper signals matched, against 14 with the switch off.

Every v1_20 result written before 7 Dec was made with the switch OFF.

Checks (7 Dec, Mac, before the commit):
- The 14 test files that name v1_20, v1_21 or v1_22: 972 passed, 0 failed.
- v1_18 3-hour identity against `identity_baselines_3dec/v118_off_3h`: equal, 26 of 26 files.
- G0: PASS (31 pass, 0 fail).
- A 2-minute v1_20 replay of a paper recording: the session clock is ON with 0 regressions.
- `step11_paper_clock.py --profile perp_perp_maker_taker_v1_20`: rc 0.
- Not run: G1 and G3 (owner 1 Dec: targeted tests, the identity and G0 only). Another session's uncommitted edits (`profiles.py` `maker.fill_lot_floor`, off by default, and its tests) were in the working copy during these runs. They are not part of this commit.
- Gate files: `gates_v120_clock_7dec/` (the comparison and G0; the replay folder is local only).

## Clock-probe delay in paper (user 6 Dec: "Measure the clock-probe delay on Tokyo")

**Code path** (read, not changed):
- Every 300 s (`CLOCK_PROBE_SECONDS`), paper's idle ticker (`paper_live._ticker`, every 50 ms) awaits `_probe_clock`.
- `_probe_clock` calls `time_integrity.probe_server_clock` for each venue in turn: 5 HTTPS round trips each through `live_feed.public_http_get`, which runs `urlopen` in `asyncio.to_thread`.
- So the event loop is NOT blocked. Only the ticker coroutine waits, and the session's timers run on the next market event instead.
- chrony is read the same way (`asyncio.to_thread(read_chrony)`).

**Measured on Tokyo, 6 Dec 08:05 UTC** (`probe_delay/probe_timing.py`: the same calls with the frozen package, 20 rounds 5 s apart, host load about 16 on 8 cores):

| | Median | p90 | Max |
|---|---|---|---|
| Binance probe (5 round trips), ms | 209 | 302 | 390 |
| Bybit probe (5 round trips), ms | 230 | 285 | 348 |
| **Whole probe = the ticker's wait, ms** | **460** | **555** | **579** |

- No probe failed.
- A 50 ms sleeper beside it woke 1.1 ms late (median) during probes and 0.2 ms otherwise; p99 57 ms against 9 ms; max 69 ms against 29 ms.
- So the loop keeps running during a probe. It runs somewhat slower, probably from the HTTP threads, and the host was loaded.

**In paper:**
- The 2-minute Tokyo smoke has no mid-run probe; its one probe ran at startup, before the first tick.
- Its tick gaps: median 51.5 ms, p99 86 ms, max 502 ms.
- The paper hour will hold about 12 mid-run probes; `probe_delay/tick_gaps.py` measures the tick gap and event lag around each one.

**Reading:**
- About every 300 s, paper's timers (order deadlines, reprice, cancel timers) can wait about 0.46–0.58 s for the next market event.
- In a busy market an event arrives within milliseconds, so the effect is small. In a quiet market a timer can run up to the probe's length late.
- A replay has no probe, so this is a paper/replay difference. It is a candidate cause for timer-driven fill differences; NOT PROVEN.
- Not changed. Moving the probe to its own task is an owner decision.

**Speed-up (user 6 Dec, "Renice mine to 0"):** at 08:08 UTC my four clock and funding processes on Tokyo were reniced from 10 to 0 with sudo (the OWN-1 arms were already at 0). Other sessions' replays there stay at 10. No run restarted. With full cores, the clock arms need about 4.7 h more and the funding arms about 7.4 h.

**Priority raise (user 6 Dec, "Allow −10 for mine"), 09:34–09:38 UTC:**
- Per-process nice had no effect because Tokyo runs cgroup v2. Each ssh launch is its own `session-N.scope` under `user-1000.slice`, every scope has weight 100, and the kernel splits CPU equally between scopes. Autogroup priority is ignored outside the root cgroup, so writing −10 to the four runs' `/proc/<pid>/autogroup` (also done) changed nothing.
- `cpu.weight.nice` was set to −10 (weight 932) with sudo on my three scopes: session-7891 (OWN-1 fix A), 7903 (funding rerun) and 7940 (clock off/on). Each scope holds only my run processes. This is a runtime setting that ends with the scope. No process restarted, and no file or profile changed.
- In a 2-minute sample after the change, my six replays each got 99–100% of a core (65% before). The other sessions' seven replays got 20–32% each (load 14 on 8 cores).
- Remaining CPU at 09:39 UTC, from the earlier per-arm totals: clock arms about 3.8 h, funding arms about 6.6 h. The OWN-1 arms are reading 29 Oct part 1121 and 982 of 1452, so about 40–65 min are left.

## Added in this order

- New source files, classes and functions: none.
- Changed: `e_paper_parity/diagnosis/step11/step11_paper_clock.py` (two optional arguments, `--profile` and `--rpi-from-profile`; default behaviour unchanged).
- Results readers: `out/integration/replay_clock_6dec/ooo_count.py`, `probe_delay/tick_gaps.py`, `probe_delay/probe_timing.py`.
- Owner decision 7 Dec: no new code. Changed: `session_monotonic_clock: true` in v1_20, v1_21 and v1_22; `step11_paper_clock.py` also sets it false for its paper-time replay; two test expectations (`test_single_candidate`, the replay-only list).
- Step 5 result: no new code. `probe_delay/tick_gaps.py` was reused unchanged on the hour. A scratch reader (not kept) read paper's processing lag before each hedge.
- Step 4 result: no new code. The rec3v readers `rotation_stall.py` and `hedge_by_rotation.py` were reused unchanged on recd4. A scratch comparison reader (not kept) read the run folders.
