# Two built-but-off switches on v1_20: before and after (order 6 Dec, owner "both")

All P&L here is EXPLORATORY.
- **Profile:** `perp_perp_maker_taker_v1_20` (CANDIDATE), with no profile changed.
- **Data:** 3 Dec recording `recd4`, Binance and Bybit, 05:42–17:57 UTC.
- **Size:** the profile's own size.
- **Fees:** the profile's fee presets.
- **Funding:** settled Binance and Bybit rates for 3 Dec, passed with `--funding-rates`.

## Reuse note (written before any run)

**Searched:**
- `strategies/arb_strategy.py` for `stale_quote_rule`, `funding_horizon` and `planned_holding_s`;
- `new_backtest/profiles.py` (`apply_overrides`);
- the earlier recd4 run wrappers: `out/integration/replay_clock_6dec/before_after/run_clock.sh` (outer 9e9ee47) and Tokyo `~/cmft_ems_20261204/run_ems.sh`;
- the funding wrapper Tokyo `~/cmft_sor_funding_20261206T062102/run_sor_funding.sh`.

**EXISTS:**
- **Run path.** `python -m new_backtest.batch_backtest session <profile> <out> --recording ... --funding-rates ... --set a.b=v --case LABEL`. `profiles.apply_overrides` is the one place a run override edits a loaded profile. A run with overrides must carry `--case`. The profile file is never edited.
- **Switch 1, C4 (owner 22 Nov).** `ArbConfig.stale_quote_rule` (`off` | `entry_checks`). The check is in `ArbStrategy.quote_validity` (around line 684); the start check is around line 485 and requires `quote_withdraw`, which v1_20 has. Withdrawals are counted by reason in `stale_rule_withdrawals`.
- **Switch 2, P6 (owner 3 Dec).** `ArbConfig.funding_horizon` (`linear` | `settlements`), computed in `_funding_settlements_bps` (around line 802).
  - The start check (around line 334) refuses `settlements` unless `arb.planned_holding_s > 0`. v1_20 does not set `planned_holding_s`.
  - So the FUND arm also sets `arb.planned_holding_s=28800`. That is v1_20's own 8 h holding (`funding_expected_holding_s: 28800`, ASSUMED), so the horizon rule is the only change.
  - `planned_holding_s` is read only when the horizon is `settlements`.
- **Run wrapper pattern.** The arguments of `run_clock.sh`: two venues, `--dataset none`, the recording instrument map and `--recording-quality`. Also from it: `nice -n 10`, the free-disk guard, gzip at the end, and done markers. Its two `--funding-rates` arguments match `run_sor_funding.sh`.

**CHANGE:** none. No code or profile changes.

**NEW:**
- `run_switches.sh`, a run wrapper in `out/`, copied from the `run_clock.sh` pattern. It holds no logic a run uses.
- A results reader in `out/` to compare the arms' outputs (written after the runs; stated below).

## Arms

| Arm | What changes against BASE | Case label |
|---|---|---|
| BASE | nothing (v1_20 as committed) | none |
| STALE | `--set arb.stale_quote_rule=entry_checks` | `stale_quote_rule_entry_checks` |
| FUND | `--set arb.funding_horizon=settlements --set arb.planned_holding_s=28800` | `funding_horizon_settlements` |

There is no combined arm. All three arms use the same frozen code, the same arguments and the same host, and run in parallel.

## Finding before the runs (from the code and the recording, not from a run)

**On these two venues the `settlements` horizon cannot evaluate Binance.**
- **Binance has no interval.** Binance's mark-price stream (`binance-mark-price-v1`) carries no funding interval: `funding_interval_hours: null` in every recd4 Binance derivative frame checked. Bybit's ticker carries `"8"`.
- **The session marks Binance unknown.** `ArbSession.on_derivative` passes `interval_known=bool(ticker.funding_interval_hours)`, so Binance enters `_funding_interval_unknown`.
- **Every evaluation falls back to the constant.** `_funding_settlements_bps` then returns NOT_EVALUABLE (`funding_horizon_not_evaluable`) and charges only `funding_holding_bps`, never an 8 h default.
- **So FUND measures "no 8 h funding term", not the settlements rule.** `funding_expected_holding_s` is not read under `settlements`.
- **FUND can only admit more.** Under `funding_credit: floor_zero` the linear term only ever adds cost. FUND can only admit as many entries as BASE, or more.
- **BASE charges the term.** In the 4 Dec v1_20 recd4 run (Tokyo `~/cmft_ems_20261204/out_v120_recd4`, no funding files, older code), `funding_term_unavailable` is 36, against 3,149,716 `no_edge` rejects.
- **The run confirms or refutes this.** The FUND arm's `funding_horizon_not_evaluable` count is checked below.

## Run

**Code:** frozen from pushed tags.
- Outer `31295eb`, tag `vm-switches-2026-12-06-outer`. Core `68a0ed1`, tag `vm-switches-2026-12-06-core`.
- Outer was 1 ahead before this order (ab87c17). Before my plain push, another session committed 31295eb (core 68a0ed1, valid_pair for paper/testnet), so my push carried both 31295eb and ab87c17. The core was already on GitHub (`git ls-remote` showed 68a0ed1).
- The other sessions' uncommitted edits (`session_replay.py`, `test_paper_queue_sim.py`, core `live_feed.py`, `paper_live.py`) are not in the package: git archive of the tags only.
- Two tags, because core and outer share one GitHub repository.

**Package:**
- `git archive` of both tags (core with the usual prefix; core `runs/ reports/ data/ .github/` and the nested copy dropped).
- 818 files: no Documents*, .env, .pem or config.yaml.
- `pkg.tgz` sha256 is in `PKG_SHA256.txt`. Heads are in `HEADS.txt`.

**VM:** Tokyo, new folder `~/cmft_switch_20261206T071326`.
- `pkg.tgz` hash OK; `sha256sum -c MANIFEST.sha256` OK for all 818 files; import smoke OK.
- Not touched: `~/cmft`, the recorders and other sessions' folders.

**Funding files:** copied from `~/cmft_sor_funding_20261206T062102/` into `funding/`, with sha256 in `funding/SHA256.txt`.

| File | sha256 | Settlements in the file (UTC) |
|---|---|---|
| Binance `funding_BINANCE_SOLUSDT_20261203.jsonl` | `25f6bc01…` | 2 Dec 16:00; 3 Dec 00:00, 08:00 (stamp +1 ms), 16:00 |
| Bybit `funding_BYBIT_SOLUSDT_20261203.jsonl` | `99362660…` | 2 Dec 16:00; 3 Dec 00:00, 08:00, 16:00; 4 Dec 00:00 |

recd4 runs 05:42–17:57 UTC, so the 08:00 and 16:00 settlements fall inside it, and both files cover them.

**Wrapper:** `run_switches.sh` (this folder, identical to the VM copy). Launched 07:14 UTC on 6 Dec. The three arms run in parallel at nice 10.
- None was refused at start: all three got past the profile and switch start checks.
- Host load at launch: about 11 other jobs on 8 cores (load 10–14); RAM was ample, with 28 GB available.

**Raw outputs (they stay on the VM):** `~/cmft_switch_20261206T071326/out_{base,stale,fund}/`, plus `{base,stale,fund}.{log,err}` and `done_*.txt`.

**Reader:** `compare_arms.py` (this folder, NEW: a results reader in `out/`). It was written after the launch, from the outputs of the 4 Dec recd4 run. Self-check: the 4 Dec run against itself gives `decisions_identical: true`.

## 29 Oct arms: BASE and STALE (user, 6 Dec: "start the 29 Oct BASE and STALE arms when the load on Tokyo is less")

**Wrapper:** `run_29oct.sh` (this folder; sha256 `eaeabb10…` since the `now` argument was added, identical to the VM copy). It uses the same frozen stage and the same VM folder as recd4.
- **FUND is not run:** the 29 Oct Binance derivative stream is the same mark-price adapter, so FUND would hit the same fallback.

**Recording arguments:** those of `out/integration/day1/run_day.py`.
- The 29 Oct capture `e9b81728…`, 29 Oct 09:56 to 30 Oct 00:00 UTC, with derivative frames.
- `--date 2026-10-29 --dataset mar2024` and run_day's labels, at the profile's own size.

**Funding: settled rates, downloaded on the VM** (user, 6 Dec: "yes, download the 29 Oct funding files on the VM").
- Command: `crypto_stat_arb.cli funding-history` from the frozen stage, public endpoints, no keys, window 29 Oct 00:00 to 30 Oct 00:30 UTC.
- Output: VM `funding/`, sha256 appended to `funding/SHA256.txt`. Nothing was written to `data/`.

| File | sha256 | Settlements (UTC): rate |
|---|---|---|
| Binance `funding_BINANCE_SOLUSDT_20261029.jsonl` | `ac290e0d…` | 29 Oct 00:00 0.00010000; 08:00 0.00000791; **16:00 0.00010000**; **30 Oct 00:00 0.00010000** |
| Bybit `funding_BYBIT_SOLUSDT_20261029.jsonl` | `9ff72958…` | 29 Oct 00:00 0.00005724; 08:00 −0.00001773; **16:00 0.0001**; **30 Oct 00:00 −0.00001194** |

- Every record has a mark price: Binance from its funding history, Bybit from the 1-minute mark-price candle.
- The settlements inside the recording are shown in bold.
- **Cross-check:** the 30 Oct 00:00 rates equal those in the 30 Oct files fetched on 29 Nov (`out/integration/c4_30oct_fullday/funding_history/`).
- Smoke with these files: BASE, 2 minutes (`smoke_29oct/base_funding`), rc 0, reconciliation RECONCILED.

**Load gate (on the VM):**
- Condition: the 5-min load average is ≤ 6.0 on 8 cores at two checks 5 minutes apart, with ≥ 8 GB RAM available and ≥ 8 GB disk free.
- When it passes, both arms start in parallel at nice 10, with the 4 GB disk guard.
- Gate log: `gate_29oct.log`. First started 07:22 UTC, at load 14.5.
- Restarted 08:07 UTC with the funding files, at load 16.1; the gate had not passed once by then (every check `ok=0`).
- The first gate process (pid 1089780) was stopped by its pid. It never started an arm: its last log line, at 08:07:21, is `ok=0`.
- **Threshold raised from 6.0 to 10.0** (user, 6 Dec: "raise the gate threshold to 10 and start them"). The second gate process (pid 1097565) was stopped by its pid at 09:37 UTC. It never started an arm; every check from 08:07 to 09:32 was `ok=0`, with load 13–16. It was relaunched with the new wrapper (sha256 `bb1988c1…`). The first check of the new gate, at 09:37:32, saw load 13.06, so `ok=0`.
- **Gate skipped; arms started at 09:38:46 UTC** (user, 6 Dec: "Start them now"). The 10.0 gate process (pid 1110848) was stopped by its pid. The wrapper got a `now` argument that skips the gate and logs it (sha256 `eaeabb10…`), and `./run_29oct.sh now` started both arms at a 5-min load of 13.09 on 8 cores, about 1.6 times oversubscribed, with 27 GB RAM available. Both passed the start checks (no refusal in the `.err` files).
- **Caveat:** the host was oversubscribed for the whole run, so wall time and speed are not comparable with other runs. The decisions did not depend on host load. Evidence: STALE matches BASE row for row up to 20:54:41, with identical event counts. The recd4 BASE arm, run on the same loaded host, also reproduces the 4 Dec v1_20 run exactly (see the 3 Dec results).

**Start-check smoke:** STALE, 2 minutes of 29 Oct (`smoke_29oct/`), rc 0. Nothing was refused at start.

**Raw outputs (they stay on the VM):** `~/cmft_switch_20261206T071326/out_29oct_{base,stale}/`, plus `29oct_{base,stale}.{log,err}`, `done_29oct_*.txt` and `done_29oct.txt`.

### 29 Oct results: BASE against STALE

EXPLORATORY.
- **Setup:** `perp_perp_maker_taker_v1_20` at the profile's own size and fee presets.
- **Data:** 29 Oct, 09:56 to 30 Oct 00:00 UTC, Binance and Bybit, with settled funding.
- **Labels:** recorder quality REJECTED, host clock UNKNOWN, and simulated fills only.

Both arms finished with rc 0: BASE at 14:55 and STALE at 14:53 UTC, each after about 5 h 15 m of wall time on the oversubscribed host, with a peak RSS of 347 MB. The reader output is `compare_29oct.json` in this folder: aggregates only, no venue order ids.

| | BASE | STALE | STALE − BASE |
|---|---|---|---|
| Book / trade events | 2,191,597 / 2,732,060 | same | 0 |
| Evaluations | 1,597,794 | 1,595,451 | −2,343 |
| Signals (strategy / rows) | 43 / 37 | 40 / 34 | −3 / −3 |
| Orders (maker / hedge) | 67 (46 / 20) | 65 (41 / 23) | −2 |
| Fills (Bybit / Binance) | 24 (12 / 12) | 26 (15 / 11) | +2 |
| Hedge chains opened | 12 | 15 | +3 |
| Hedge chains ESCALATED → UNWINDING | 1 | 5 | +4 |
| Pairs fully hedged / not | 11 / 1 | 10 / 5 | |
| Stale-rule withdrawals (`quote_withdrawn:stale_rule:cross_venue_skew`) | 0 | 3 | +3 |
| Breaker trips (`consecutive_failures 3 >= 3`, manual reset only) | 1, at 21:06:22 | 1, at 21:05:30 | 52 s earlier |
| Signals blocked by the breaker | 516,733 | 519,724 | |
| Positions at the end (Bybit / Binance) | +0.4 / −0.4 | +0.4 / −0.4 | same |
| Trading P&L | +0.0320 | +0.0120 | −0.0200 |
| Fees at fill time | −0.1157 | −0.1157 | 0.0000 |
| Funding (2 settlements: 29 Oct 16:00, 30 Oct 00:00) | +0.0043 | +0.0043 | 0 |
| **Strategy equity P&L, USDT** | **−0.0794** | **−0.0994** | **−0.0200** |
| Identity residual | 0 | 0 | |
| Pair net bps, mean / median (n) | −3.67 / −2.7 (11) | −3.56 / −2.7 (10) | |
| Pair net USDT, fully hedged rows | −0.0625 | −0.0258 | |
| Economics gate | PASS | PASS | |

#### Where the arms part

All decisions are identical up to 20:54:41.

| # | Time (UTC) | BASE | STALE |
|---|---|---|---|
| 1 | 20:54:41.026 | sig18 quote withdrawn, `edge_below_threshold` | the same quote withdrawn at the same instant, labelled `stale_rule:cross_venue_skew` |
| 2 | 21:02:00 | sig25 withdrawn at .813 for edge | withdrawn 166 ms earlier, at .647 |
| 3 | 21:03:23 | sig26 withdrawn at .407 for feed health | withdrawn 10 ms earlier, at .397 |
| 4 | 21:05:29.904 | sig34 quote (Bybit SELL 1.0 at 95.80) amended to 95.81, which crosses; the venue cancels it and no fill follows | the stale rule withdraws the same quote instead; the withdrawal is still in flight when a trade fills it at 21:05:30.180 |

Rows 1–3 change no fill.

Row 4 is the decision that matters:
- **The mid moves against STALE right after the fill:** −7 bps after 0.1 s and −11 bps after 1 s.
- **The hedge fails:** all five Binance IOC hedges at 95.80 expire unfilled. The unwind buys 1.0 at 95.84 as a taker.
- **That trips the breaker:** this is the third consecutive hedge failure, so the breaker trips at 21:05:30.
- **BASE runs into the same pattern later:** its sig37 at 21:06:22 has one unfilled hedge leg and an unwind, and that trips BASE's breaker 52 s after STALE's.
- **Both arms then stay tripped until the recording ends:** manual reset only, about 2 h 54 m.
- **First differing rows (reader):** signals row 35 (BASE's three extra signals come after STALE's trip); orders row 35 (the sig18 withdrawal label); fills row 21 (BASE 0.2 at 95.84 at 21:06:22, against STALE's sig34 fill).

#### What this says (one day, one changed trade, so it is not a statistic)

- **Mechanism:** on 29 Oct the C4 rule did not avoid a fill. In its one decision that changed the outcome, it replaced an amend with a cancel. The amend would have crossed and been cancelled by the venue at once. The cancel left the quote resting for its round trip, and an adverse trade took it.
- **Net effect:** −0.0200 USDT and a breaker trip 52 s earlier. The rest of the day is identical in substance, because both arms are tripped from about 21:06.
- **Earlier run, same direction:** in the 30 Oct v1_18 measurement (`out/integration/c4_30oct_fullday_funding/`), ON also lost: +0.0782 → +0.0429 with funding, 7 withdrawals.
- **Breaker caveat:** the breaker trips in both arms at about 21:06 and blocks the last 2 h 54 m. That trip comes from `consecutive_failures` on simulated hedges against a REJECTED-quality recording. It is a different trip from the 20:54:13 false trip that `breaker.count_per_maker_order` removed (v1_19).

#### Reporting gap found (fixed later the same day; see "Fix" below)

- **The block is missing:** the `stale_quote_rule` block that `session.py` `breaker_report` should write (`withdrawn_by_reason`, `withdrawn`) is absent from the STALE outputs, although the rule was on.
- **Cause (confirmed later):** not the core guard, which is correct. `new_backtest/session_replay.py` `write_evidence` never copied the block into `stop_quoting`. See "Fix" below.
- **Where the count above comes from:** the orders' and quote records' end reasons, not from that block.

## 3 Dec (recd4) results: BASE, STALE and FUND

EXPLORATORY.
- **Setup:** `perp_perp_maker_taker_v1_20` at the profile's own size and fee presets.
- **Data:** recd4, 3 Dec, 05:42–17:57 UTC, Binance and Bybit, with settled funding (4 settlements booked).
- **Fills:** simulated only.
- **Finish:** all three arms ended with rc 0. FUND finished at 15:46 UTC, STALE at 15:58 and BASE at 16:00, after 8 h 32 m to 8 h 46 m of wall time on the oversubscribed host, with a peak RSS of about 370 MB.
- **Reader output:** `compare_recd4.json` in this folder.

**Load check:** the BASE arm reproduces the 4 Dec v1_20 recd4 run (Tokyo `~/cmft_ems_20261204/out_v120_recd4`, run without funding files):
- the counts match: 76 signal rows, 143 orders, 44 fills, 22 pairs, all fully hedged;
- the P&L matches: equity minus funding = 0.14633 + 0.00915 = 0.15548, which is the 4 Dec +0.1555.

STALE's P&L is identical to BASE's, digit for digit. All three arms ran in parallel at a load of 13–18.

| | BASE | STALE | FUND |
|---|---|---|---|
| Book / trade events | 2,464,803 / 4,136,225 | same | same |
| Evaluations | 2,053,903 | 2,053,903 | 1,535,458 (breaker blocks from 14:47) |
| Signals (strategy / rows) | 80 / 76 | 80 / 76 | 93 / 87 |
| Orders (maker / hedge) | 143 (119 / 24) | 143 (119 / 24) | 174 (132 / 41) |
| Fills (Bybit / Binance) | 44 (22 / 22) | 44 (22 / 22) | 80 (40 / 40) |
| Pairs, fully hedged / not | 22 / 0 | 22 / 0 | 39 / 1 |
| Hedge chains ESCALATED → unwind | 0 | 0 | 1 (14:47:14) |
| Stale-rule withdrawals | 0 | 2 | 0 |
| Breaker trips | 0 | 0 | 1, at 14:47:14: `failure_rate 2/20 = 10% > 5%`, manual reset only |
| Signals blocked by the breaker | 0 | 0 | 632,808 (14:47 to 17:57) |
| Positions at the end (Bybit / Binance) | +1.0 / −1.0 | +1.0 / −1.0 | +0.3 / −0.3 |
| Trading P&L | +0.3880 | +0.3880 | +0.5610 |
| Fees at fill time | −0.2325 | −0.2325 | −0.4964 |
| Funding (Binance / Bybit) | −0.0091 (−0.0323 / +0.0232) | same | −0.0031 (−0.0170 / +0.0139) |
| **Strategy equity P&L, USDT** | **+0.1463** | **+0.1463** | **+0.0614** |
| Identity residual | 0 | 0 | 0 |
| Pair net bps, mean / median (n) | +3.53 / +1.98 (22) | same | +1.13 / +0.31 (39) |
| Pairs with negative net bps | 3 | 3 | 13 |
| Pair net USDT (fully hedged rows) | +0.1655 | +0.1655 | +0.0955 |
| Economics gate | PASS | PASS | PASS |

### STALE on 3 Dec: neutral

- **Two withdrawals, both earlier than BASE's:** BASE withdrew these two quotes later for `reprice:max_age`.
  - sig3 at 07:10:11.873 (`hedge_touch_stale`), 4.7 s before BASE's withdrawal at 07:10:16.552.
  - sig25 at 13:59:27.277 (`cross_venue_skew`), 2.1 s before BASE's at 13:59:29.353.
- **Nothing else changed:** no signal, no fill, no hedge and no P&L. The first differing order row is 10 (sig3); the signals and fills are identical.
- **The only other change:** `maker_limit` rejects fell from 1,035 to 927, because the withdrawn quotes were not resting during those seconds.

### FUND on 3 Dec: worse, and not a test of the settlements rule

- **Every horizon check fell back, as found before the runs.** `funding_horizon_not_evaluable` = 2,245,238. That is a per-check counter, more than the 1,535,458 evaluations, and no check was evaluable: Binance's mark-price stream carries no funding interval. So FUND measures "the 8 h linear funding term removed" (only `funding_holding_bps` remains). It does not measure the settlements rule.
- **The extra entries are thin:**
  - Without the term, 13 more strategy signals pass (93 against 80), from 05:42:29, against BASE's first at 05:50:18.
  - By the breaker trip at 14:47:14, FUND has 40 pairs against BASE's 18.
  - The added pairs are thinner: mean pair net +1.13 against +3.53 bps, with 13 negative pairs against 3.
  - Fees double (−0.496 against −0.233) and use up the higher trading P&L.
- **The breaker:**
  - **Cause:** two hedge IOCs found nothing inside their cap, at 13:11:34 and 14:47:14. With FUND's higher hedge count, 2 of the last 20 hedges failed, which is 10% against the 5% limit, so it trips at 14:47:14 and stays tripped.
  - **Cost:** BASE's four pairs after that time (+0.0354) are missed.
  - **Not a recorder artifact:** both failures are 6.2 s and 5.7 s after the last recorder part closed (file mtimes of `part-001688` and `part-002117`), outside the ~0.75 s rotation block (`out/integration/sor_desk_5dec/PART9_FOLLOWUP.md` item 4). So the trip is not attributed to the rotation stall, though recd4 as a whole still carries that caveat.
- **Without the breaker, FUND is still worse:** before 14:47:14, FUND's pairs net +0.0955 against BASE's +0.1301 over the same period.
- **Funding difference:** FUND's smaller realised funding (−0.0031 against −0.0091) comes from different positions at the settlements, not from the rule.

## Recommendation (the owner decides; no profile was changed)

**Switch 1, `arb.stale_quote_rule: entry_checks`: leave it off in v1_20.** None of the three days shows a benefit:

| Day | Profile | Effect of turning it on |
|---|---|---|
| 3 Dec | v1_20 | neutral: two withdrawals moved 2–5 s earlier, no fill changed |
| 29 Oct | v1_20 | −0.0200 USDT: one trade where an in-flight withdrawal was filled, where BASE's amend had been cancelled by the venue at once; breaker 52 s earlier |
| 30 Oct (earlier run) | v1_18 | −0.035 USDT (+0.0782 → +0.0429) |

- This is three days, with one or two changed trades on each, so it is not a statistic.
- **Design question for the owner (no fix proposed):** should the stale rule defer to an amend already in flight, when the venue would cancel that amend at once anyway (the 29 Oct case)?

**Switch 2, `arb.funding_horizon: settlements`: do not enable it.**
- On these venues it degenerates into "no 8 h funding term". That admitted thinner entries, doubled the fees and lowered equity P&L from +0.1463 to +0.0614. In pair net USDT it is −0.035 worse even before the breaker trip.
- The settlements rule itself is still untested. It needs a Binance funding interval, which the mark-price stream does not carry. Where that interval should come from (for example the venue's funding-info endpoint, or a configured 8 h) is the owner's decision.

## Follow-ups (not done in this order)

- ~~The `stale_quote_rule` summary is missing~~: fixed the same day (user: "Do this task here"); see "Fix" above. The cause was the replay writer, not core.
- **The Binance funding-interval source for the settlements rule:** owner decision, above.

## Fix: the `stale_quote_rule` summary in `session_limits_and_stops.json` (user, 6 Dec: "Do this task here")

### Reuse note (written before the code)

**Searched:**
- core `session.py` `breaker_report`;
- `new_backtest/session_replay.py` `write_evidence`, which builds `session_limits_and_stops.json`;
- `tests/test_session_replay.py` (`RunRecordInterlockAndCompare`) and `tests/test_phase3.py` (C4 tests).

**Cause (confirmed, not the one suspected above):**
- The core guard is correct. `session.strategies` holds the `ArbSessionStrategy` shim, whose `.strategy` is `CrossVenueArbStrategy` with the `.config`, and the counters `stale_rule_withdrawals` sit on the shim. So `breaker_report()` does contain `stale_quote_rule` when the rule is on.
- `write_evidence` copies chosen keys of `breaker_report()` into `stop_quoting`: `breaker`, `hedge_dust_carry`, `feed_health`, `session_limits`, `no_requote`, `close_withdraw` and `amend_guard`. `stale_quote_rule` was never added.
- Paper (`session.py` `out["breaker_and_gate"]`) writes the whole `breaker_report()`, so it is not affected.

**EXISTS:** `session_replay.write_evidence` (the one writer of the file) and its `close_withdraw` copy line, which copies the key only when it is present.

**CHANGE:**
- **Writer:** one copy in `write_evidence`, `**({"stale_quote_rule": ...} if "stale_quote_rule" in report else {})`, the same pattern as `close_withdraw`. With the rule off the key is absent, so every off profile writes byte-identical output (v1_18 identity).
- **Test:** one new test in `RunRecordInterlockAndCompare`. With the rule off there is no key; with it on, the block carries the withdrawals by reason and their total.

**NEW:** no file, no class and no new function besides that test method. Core is not changed.

**Backup:** `crypto_MFT_arb_platform/_backups/stale_block_fix_20261206T165117Z/`.

## Added in this order

- `run_switches.sh`: run wrapper (in `out/`) for the three recd4 arms.
- `run_29oct.sh`: run wrapper for the two 29 Oct arms, with the load gate and the `now` argument.
- `compare_arms.py`: results reader (in `out/`); reads saved outputs only.
- `compare_29oct.json`, `compare_recd4.json`: reader outputs.
- Fix (later the same day): one copied key in `new_backtest/session_replay.py` `write_evidence`, so the replay writes `stale_quote_rule` when the rule is on.
- New test method `RunRecordInterlockAndCompare.test_the_stale_quote_rule_block_reaches_the_limits_file_only_when_the_rule_is_on` in `tests/test_session_replay.py`: checks the off and on cases. It fails without the fix.
- `gates/run_gates.sh`: gate wrapper in `out/`.
- `run_stale_rerun.sh`, `run_base29_rerun.sh`: run wrappers (in `out/`) for the STALE rerun and the 29 Oct BASE on the newer code.
- `compare_29oct_rerun.json`, `compare_recd4_rerun.json`: reader outputs for the reruns.
- No source files and no classes. No profile change. Core is unchanged.

### Fix: gates (Mac, working copy, 6 Dec)

| Gate | Result |
|---|---|
| Targeted tests: `tests/test_session_replay.py` and `tests/test_phase3.py` | 389 passed, 17 subtests passed, 0 failed |
| New test without the fix (`session_replay.py` from the backup, for one run) | fails, as it should; it passes with the fix |
| v1_18 3-hour identity against `identity_baselines_3dec/v118_off_3h` | **equal, 26/26 files**, none different (`gates/runs/compare_v118_off_3h.json`) |
| G0 (`scripts/compare_baselines.py hashes`) | **PASS**: pass 31, fail 0 (`gates/g0_hashes.txt`) |

**Not run:** G1 and G3 (owner's 1 Dec rule: targeted tests, the v1_18 identity and G0 are enough), and no rerun of the STALE arms on the VM. The fix only adds a key to the written file and changes no decision.

**Kept on the Mac, not committed:** the identity run folder `gates/runs/v118_off_3h/`.

## STALE rerun with the fix (user, 6 Dec: "rerun the STALE arms on the VM with the fix")

**Purpose:** get the `stale_quote_rule` summary written by the run itself on both days, and check that the fix changes no decision.

**Code:** frozen from pushed tags.
- Outer `305a8bc`, tag `vm-stale-rerun-2026-12-06-outer`, which contains the fix. Core `2645af8`, tag `vm-stale-rerun-2026-12-06-core`.
- These heads are newer than the first run's (outer 31295eb, core 68a0ed1). Other sessions' commits since then include, in core: the per-slice router fix, the SOR open-item and Bybit doc fixes, cost-dictionary headings and a docstring; in outer: the v1_21 Tier 2 record and a study.

**Package:** `git archive` of both tags, with the usual drops. 819 files: no Documents*, .env, .pem or config.yaml. `pkg.tgz` sha256 `6c436f0f…`.

**VM:** Tokyo, new folder `~/cmft_stale_rerun_20261206T170154`.
- `pkg.tgz` hash OK; all 819 manifest hashes OK; import smoke OK.
- Funding files copied from `~/cmft_switch_20261206T071326/funding/`, with the same four sha256 values as above.

**Wrapper:** `run_stale_rerun.sh` (this folder, sha256 `2a7db077…`, identical to the VM copy).
- Two arms in parallel at nice 10, with the 4 GB disk guard: `stale3dec` (the recd4 arguments of `run_switches.sh`) and `stale29oct` (the arguments of `run_29oct.sh`), each with `--set arb.stale_quote_rule=entry_checks`.
- Launched 17:03 UTC at a 5-min load of 5.4, with 27 GB RAM free. Neither arm was refused at start.

**Check planned when they finish:** compare each rerun with the first STALE run of the same day (`compare_arms.py`).
- **Decisions identical:** the fix and the newer heads changed nothing, and the comparisons above stand.
- **Any decision differs:** the newer heads changed behaviour. A BASE on these heads is then needed before the rerun can be compared with a BASE.

**Raw outputs (they stay on the VM):** `~/cmft_stale_rerun_20261206T170154/out_{stale3dec,stale29oct}/`.

**State at 17:49 UTC (user, 6 Dec: keep the rerun; report the time left and the paper hour's state; pause STALE if the paper hour waits on load):**
- **Fill-parity paper hour** (`~/cmft_fillparity_20261206T074547`): **already started** at 16:53:53 UTC, with `--now` and at load 5.00, so it is not waiting and STALE was not paused.
  - **Caveat for that measurement:** this rerun started at 17:03, 10 minutes into the paper hour, and the host load then rose to about 8.3 (`load_during.txt`). The paper hour's processing times from 17:03 on were taken on a busier host.
- **STALE rerun progress** at 46 minutes:
  - recd4 at part 586 of 2,789 (21%); about 3 h left, so around 20:45 UTC;
  - 29 Oct at part 361 of 1,453 (25%); about 2 h 20 m left, so around 20:10 UTC.
  - Both are rough estimates.
- **29 Oct BASE on the newer code** (user: "the decision-identity check against BASE on the newer code"): `run_base29_rerun.sh` (sha256 `0621bcbf…`).
  - Same stage and same 29 Oct arguments, without the stale-rule override.
  - It waits for the paper hour's `done.txt`, then runs at nice 10. Outputs: `out_base29oct/`.

### 29 Oct rerun results: STALE and BASE on the newer code (EXPLORATORY, 29 Oct, one day)

- **Setup:** `perp_perp_maker_taker_v1_20` at its own size and fee presets. 29 Oct 09:56 to 30 Oct 00:00 UTC, Binance and Bybit, settled funding (2 settlements).
- **Labels:** recorder quality REJECTED, host clock UNKNOWN, simulated fills only.
- **Code:** outer 305a8bc and core 2645af8, which include the fix.
- **Runs:** both ended with rc 0.
  - `stale29oct` ended at 19:47:36 UTC (2 h 44 m wall time).
  - `base29oct` started 18:14:48 and ended at 20:27:52 UTC (2 h 13 m wall time).
  - Peak RSS 346 MB each.
- **Reader output:** `compare_29oct_rerun.json` (aggregates only, no venue order ids). BASE is `out_base29oct`; the arms are `out_stale29oct` and the first run's `out_29oct_base` and `out_29oct_stale`.

**Decision-identity checks:**

| Check | Result |
|---|---|
| BASE on the newer code against the first BASE (31295eb / 68a0ed1) | **identical**: no differing row in signals, orders or fills; same P&L to the last digit |
| STALE rerun against the first STALE | **identical** (reader run with the first STALE as its base): no differing row |
| STALE rerun against BASE on the newer code | differ, at the same rows as in the first run: orders row 35 (the sig18 withdrawal label, 20:54:41.026), fills row 21 (STALE's sig34 fill at 21:05:30.180 against BASE's fill at 21:06:22), signals row 35 (BASE's extra signals after STALE's trip) |

So the newer heads and the fix changed no decision on 29 Oct. The table and the "where the arms part" analysis in "29 Oct results" above stand unchanged.

**The run's own `stale_quote_rule` block** (`session_limits_and_stops.json`, `stop_quoting`):

`mode entry_checks`, `withdrawn_by_reason {stale_rule:cross_venue_skew: 4}`, `withdrawn 4`. BASE has no block, as expected with the rule off.

- **Four withdrawals sent, not three.** The rule sent four withdrawals, all for cross-venue skew: 20:54:40.996, 21:02:00.272, 21:03:23.118 and 21:05:29.901 UTC.
  - The first three ended as cancels with `quote_withdrawn:stale_rule:cross_venue_skew`. These are the 3 counted from end reasons in the first run.
  - The fourth is sig34 (row 4 of "where the arms part"). A trade filled it at 21:05:30.180 while the withdrawal was in flight. Its quote record has end state `filled`, and the stale-rule reason is only in `end_reason_detail`.
- **What the two counts mean:** the block counts withdrawals sent; the order end reasons count withdrawals that ended in a cancel. The hand count in the first run's table ("3") is right for cancels.

**P&L, USDT (EXPLORATORY, 29 Oct, one day, v1_20 at the profile's own size, fees at fill time, settled funding):**

| | BASE (newer code) | STALE rerun | STALE − BASE |
|---|---|---|---|
| Trading P&L | +0.0320 | +0.0120 | −0.0200 |
| Fees at fill time | −0.1157 | −0.1157 | 0.0000 |
| Funding | +0.0043 | +0.0043 | 0 |
| **Strategy equity P&L** | **−0.0794** | **−0.0994** | **−0.0200** |
| Breaker trip | 21:06:22 | 21:05:30 | 52 s earlier |
| Economics gate | PASS | PASS | |

These match the first run.

**Load caveat:** both runs overlapped other work. STALE overlapped the fill-parity paper hour from 17:03 to 18:05, and BASE ran while the recd4 STALE rerun was still going (load about 4 to 9). This affects wall time only. Every decision matched the first runs, which were made on a different host load.

### 3 Dec (recd4) rerun results: STALE on the newer code (EXPLORATORY, 3 Dec, one day)

- **Setup:** `perp_perp_maker_taker_v1_20` at its own size and fee presets. recd4 3 Dec, Binance and Bybit, with settled funding.
- **Run:** `stale3dec` ended with rc 0 at 20:49:36 UTC: 3 h 46 m wall time, peak RSS 369 MB.
- **Reader output:** `compare_recd4_rerun.json`. BASE is the first run's `out_base` (31295eb / 68a0ed1); the arms are `out_stale3dec` and the first `out_stale`.
- **No 3 Dec BASE on the newer code:** the rerun matches the first STALE row for row, so the newer heads changed no decision on this day either. The first BASE therefore stands as the reference.

**Decision-identity checks:**

| Check | Result |
|---|---|
| STALE rerun against the first STALE | **identical** (reader run with the first STALE as its base): no differing row |
| STALE rerun against BASE | signals and fills identical. Orders differ from row 10, the sig3 withdrawal label and time, as in the first run. |

**The run's own `stale_quote_rule` block:** `mode entry_checks`, `withdrawn_by_reason {stale_rule:hedge_touch_stale: 1, stale_rule:cross_venue_skew: 1}`, `withdrawn 2`.
- Sent at 07:10:11.853 (sig3) and 13:59:27.253 (sig25) UTC.
- Both ended as cancels, so here the block equals the hand count from the order end reasons.

**P&L, USDT:** STALE +0.1463, the same as BASE to the last digit.
- Trading +0.3880, fees −0.2325, funding −0.0091.
- 0 breaker trips. Economics gate PASS.

**Conclusion of the rerun (both days):**
- The fix writes the block whenever the rule is on.
- The newer heads (outer 305a8bc, core 2645af8) changed no decision on either day.
- The results and the recommendation above (keep `arb.stale_quote_rule` off) stand.
