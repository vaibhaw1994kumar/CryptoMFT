# v1_20: Bybit fee tier VIP 5 -> Supreme, then the pin (owner 7 Dec)

Owner, 7 Dec 2026: fee tiers "SUPREME Bybit (... Perpetual & Expiry Contracts Fees: 0.0000% maker / 0.0300% taker)" and "yes pin v1_20". Mapping and the spot-vs-perp point: `out/integration/owner_decisions_7dec/DECISIONS.md` row 8.

## Reuse note (written before any change)

- EXISTS:
  - `crypto_stat_arb/fees.py` `FEE_TIERS["bybit_perp_supreme_vip"]`: maker 0.0 / taker 3.0 bps, PUBLIC_SCHEDULE_UNVERIFIED, conservative. Added 4 Dec for the capital plan, and equal to the owner's figures. No new tier is needed.
  - `profiles/perp_perp_maker_taker_v1_20.yaml` `fee_presets.bybit` (now `bybit_perp_vip5`), and its `labels.fees` provenance line.
  - `batch_backtest session --set fee_presets.bybit=...` (`profiles.apply_overrides`): measures the change before the file is edited.
  - `out/integration/day1/run_day.py`, the full 29 Oct day as the lot-floor re-measure ran it (`v1_20_lot_floor_7dec/run.sh`).
  - The pin: the GATES.md pin block (section 7), checked by `scripts/compare_baselines.py hashes` (G0). v1_18's pin is a `profiles | PINNED | sha | path` line in that block, with no freeze file.
  - Profiles copied from v1_20: v1_21 and v1_22 (TEST) also set `bybit_perp_vip5`. `tests/test_feed_health` pins the exact keys where v1_21 differs from v1_20.
- CHANGE:
  - v1_20 `fee_presets.bybit: bybit_perp_supreme_vip`, the `labels.fees` line and a header line.
  - The same in v1_21 and v1_22: they are TEST copies of v1_20, the tier is a fact about the account, and the v1_21-vs-v1_20 key pin stays as it is.
  - `GATES.md`: the v1_20 row becomes PINNED, and a `profiles | PINNED` line goes into the pin block. The v1_21 and v1_22 hashes are observed, not pinned.
  - `CLAUDE.md`: the candidate text.
- NEW: no source file, class or function. This results folder and its run wrapper `run.sh` (no logic).

## Before/after: method (written before the runs)

- Tree: a git archive of the pushed heads, outer 7b3cc14 / core f5c69f7, in the scratchpad. v1_20 there has the lot floor on (sha 9ee95a23).
- Arms:
  - `before_1` = v1_20 as committed;
  - `after_1` = v1_20 + `--set fee_presets.bybit=bybit_perp_supreme_vip`.
- Day: 29 Oct, full day. Size 1, hedge minimum notional 5, the in-sample regime boundaries, settled funding from `sor_desk_5dec/funding_29oct`.
- Host and label: Mac. EXPLORATORY: simulated fills, one day, Bybit maker 1.0 -> 0.0 bps, taker 3.2 -> 3.0 bps (Binance VIP 9 taker 1.7 unchanged).
- Expected direction: a maker-hedge pair costs 2.7 -> 1.7 bps, so the edge gate admits more signals. Decisions CAN change.

## Before/after: result (29 Oct full day, size 1, Mac, run once each; EXPLORATORY)

Both arms ran from the same frozen tree, outer 7b3cc14 / core f5c69f7, with rc 0 and RECONCILED, economics gate PASS, funding COMPLETE.
- `before_1` booked Bybit `bybit_perp_vip5` (1.0 / 3.2 bps); `after_1` booked `bybit_perp_supreme_vip` (0.0 / 3.0 bps).
- Binance `binance_perp_vip9` (0.0 / 1.7) in both.
- `compare_before_vs_after.json` (compare_sessions): 29 of 32 output files differ. The change reaches decisions, as expected.

| | before_1 (Bybit VIP 5) | after_1 (Bybit Supreme) |
|---|---|---|
| Signals / orders / fills | 37 / 67 / 24 | 161 / 276 / 88 |
| Pairs in pair economics | 11 | 44 |
| Pair gross, mean / median bps | -0.97 / 0.00 | +3.94 / +4.04 |
| Pair net, mean / median bps (p5 .. p95) | -3.67 / -2.70 (-6.89 .. +1.36) | +2.24 / +2.34 (-1.70 .. +8.59) |
| Unhedged interval, mean s | 0.190 | 0.016 |
| Trading P&L, USDT | +0.032 | +0.236 |
| Fees at fill time, USDT | -0.116 | -0.215 |
| Funding, USDT | +0.004 | +0.021 |
| Strategy equity P&L, USDT | -0.079 | +0.042 |
| Breaker trips / escalated hedge chains / unwinds | 1 / 1 / 1 (the known 21:06 UTC trip; no new entry after it) | 0 / 0 / 0 |
| Position at the end | Bybit +0.4 / Binance -0.4 (hedged) | Bybit +2.0 / Binance -2.0 (hedged) |

The lower maker fee lets about four times as many signals through the edge gate. The run also took a different path and never tripped the breaker, so it traded all day.

Not shown:
- The lift comes from a fee schedule that is PUBLIC_SCHEDULE_UNVERIFIED: the account's own SOLUSDT rates have not been read. A live session reads them at start-up and refuses a mismatch.
- One day, size 1, simulated fills, so there is no confidence interval (one block).
- The breaker difference is a different decision path, not evidence that the breaker is fixed.
- Size 100 was not run.

## Gates

- Targeted tests (the 99 files): 3,073 passed, 0 failed, 2 skipped, 13 xfailed (`gates/tests.out`).
- `test_live_feed_a9.py` alone:
  - first run: 1 failed (`RecorderIoThread` throttled-writer timing), beside a running replay;
  - rerun: 33 passed (`gates/tests_a9_alone_rerun.out`).
  - The profile change does not reach the recorder.
- v1_18 3-hour identity against `identity_baselines_3dec`: 26 / 26 equal.
- G0 before the commit: 1 FAIL, as expected (v1_20 on disk equals the new pin; HEAD still held 9ee95a23).
- G0 after commit 8f4e728: PASS, 32 pass and 0 fail, with v1_20 "disk and HEAD match" (`gates/g0_after_commit.txt`). `hashes-selftest`: PASS, 15/15.
- G1 and G3: not run (owner's rule of 1 Dec).

## Pin

v1_20 PINNED at `ce1f11d9a38f0507cb304a6ae9e1e70182b05ad9f7762f18e0e05b234cd6268e`: a `profiles | PINNED` line in the GATES.md pin block and the section 3 row, plus the CLAUDE.md candidate text.
- v1_21: `92b9c3ab...` (TEST, observed, not pinned).
- v1_22: `bb2dae70...` (TEST, observed, not pinned).

Step 13b of the build instructions asks for Step 2 and Step 10 to be rerun on the pinned version. Handed to the SOR build session: the Step 2 queue still running on Tokyo uses the pre-lot-floor, pre-fee v1_20.

## Added in this order

- New files: this results folder (RESULTS.md, `run.sh` run wrapper, `gates/run_gates.sh` and `gates/test_files.txt`, logs, `compare_before_vs_after.json`).
- New classes: none.
- New functions: none.
