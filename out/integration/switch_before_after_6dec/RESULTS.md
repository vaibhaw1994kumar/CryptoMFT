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
- **Caveat:** the host was oversubscribed for the whole run. Wall time and speed are not comparable with other runs. The decisions are unaffected, because the replay is event-driven.

**Start-check smoke:** STALE, 2 minutes of 29 Oct (`smoke_29oct/`), rc 0. Nothing was refused at start.

**Raw outputs (they stay on the VM):** `~/cmft_switch_20261206T071326/out_29oct_{base,stale}/`, plus `29oct_{base,stale}.{log,err}`, `done_29oct_*.txt` and `done_29oct.txt`.
