# maker.fill_lot_floor ON in v1_20 (user 7 Dec: "Yes, with a re-measure")

The switch floors each simulated maker fill to the venue's lot. It was built OFF on 7 Dec (core 9f96308). Its reported-cumulative follow-up is core 879bb95. Its before/after on the 3 Dec rec3v arms is in `out/integration/sor_desk_5dec/SOR_DESK_RESULTS.md` (item 14 and "Fill lot floor follow-up").

It changes simulated fills only: replay and paper, behind the simulated adapter. A testnet or live session's fills come from the venue, and the switch is not read there.

## Reuse note (written before any change)

- EXISTS:
  - `profiles/perp_perp_maker_taker_v1_20.yaml`, `maker:` block: the profile sets each maker switch there.
  - `new_backtest/profiles.py`: the `Switch("maker.fill_lot_floor", "LEGACY_COMPAT")` row and its note.
  - `tests/test_feed_health.test_v1_21_is_v1_20_plus_...`: pins the exact set of keys where v1_21 differs from v1_20.
  - `out/integration/GATES.md` (v1_20 row, observed sha256) and `CLAUDE.md` (the candidate's switch list): both are updated whenever v1_20 changes, as on 7 Dec for the observe-only switches.
  - Re-measure: `out/integration/day1/run_day.py` on 29 Oct, as `tier3_onoff_6dec` ran v1_20 (full day, sizes 1 and 100). The 3-hour window used for v1_20's earlier changes has no fill, so it cannot show this switch.
- CHANGE:
  - v1_20 `maker.fill_lot_floor: true` (v1_20 only: the yes names v1_20; v1_21 and v1_22 unchanged).
  - The switch note in `profiles.py` names v1_20.
  - The test's expected difference set gains `maker.fill_lot_floor`, with an assertion that v1_20 sets it and v1_21 does not.
  - GATES.md v1_20 sha256 and CLAUDE.md candidate text.
- NEW: no source file, class or function. This results folder, and one run wrapper `run.sh` (a short-lived wrapper, no logic).
- v1_20 stays the CANDIDATE, not frozen, not pinned. v1_18 (pinned) is untouched, so its 3h identity is still the gate.

## Built as noted

- `profiles/perp_perp_maker_taker_v1_20.yaml`: `maker.fill_lot_floor: true`, plus a header line. sha256 a6f85f70… → 9ee95a2363832701… v1_21 and v1_22 unchanged.
- `new_backtest/profiles.py`: the switch note names v1_20. Text only.
- `tests/test_feed_health.py`: v1_21 against v1_20 now differs by `maker.fill_lot_floor` too; v1_20 sets it and v1_21 does not.
- `out/integration/GATES.md` (v1_20 sha256) and `CLAUDE.md` (the candidate's list).

## Re-measure: v1_20 before/after, 29 Oct, full day, size 100 (EXPLORATORY)

**Settings** (`run.sh`; the 6 Dec `tier3_onoff_6dec` size sweep):
- Size 100 SOL, gross 500, capital 25,000 USDT per venue: ASSUMED.
- hedge-min-notional 5, the in-sample regime boundaries.
- Settled funding from `sor_desk_5dec/funding_29oct`.
- Latency: the profile's own setting (`tokyo_host_measured` with recorded truth books), as on 6 Dec.
- The 29 Oct recording is quality REJECTED; host clock UNKNOWN.
- Fees as in the profile: Bybit `bybit_perp_vip5` + Binance `binance_perp_vip9` (core tiers, PUBLIC_SCHEDULE_UNVERIFIED; checked in `after_100/` outputs). The Bybit Supreme fee change comes next, in the pin session.

**Code:**
- Before: git archive of outer 1577bb9 / core 879bb95, v1_20 as committed.
- After: the same commits plus only this order's diff.
  - The first after run was lost when the Mac rebooted on 7 Dec. Its tree was rebuilt from the same two commits, and the after run ran once, rc 0.
- Both runs: ledger RECONCILED, economics gate 0 failures (6 Dec, without funding files: 2 failures).
- The size-1 control pair was not run (dropped after the reboot to keep this short). On 6 Dec v1_20 at size 1 had 0 off-grid fills on this day, so the switch has nothing to act on there.

| | Before (switch off) | After (switch on) |
|---|---|---|
| Fills / maker fills | 221 / 111 | 218 / 109 |
| Fills off the lot grid | 13 (e.g. 0.077078708384, 70.622921291616) | 0 |
| Orders ending off the grid | 1 | 0 |
| Bybit buy / sell, SOL | 713.3 / 213.366904055391 | 713.4 / 213.4 |
| Binance sell / buy, SOL | 713.29 / 213.36 | 713.40 / 213.4 |
| Pairs not fully hedged | 14 (e.g. 0.077 hedged 0.07, 12.364 hedged 12.36) | 0 |
| Pair gross bps, mean (n) | 2.72 (110) | 2.69 (109) |
| Pair net bps, unweighted mean (n) | −17.80 (97) | −0.01 (109) |
| Pair net bps, quantity-weighted | 1.98 | 2.38 |
| Pair net bps, median | 0.72 | 1.40 |
| Pair net USDT | 14.16 | 21.57 |
| Equity at book mids, USDT | 10.29 | 11.92 |
| End position Bybit / Binance | 499.933095944609 / −499.93 | 500.0 / −500.00 |
| Residual at end, SOL | 0.003095944609 | 0 |
| Breaker | 1 trip (+ 1 dust flatten) | 1 trip |

**Reading.**
- With the switch on, every fill and every order ends on the lot grid, every pair is fully hedged, and the day ends exactly 500 / −500 with no residual.
- The unweighted mean net moves from −17.80 to −0.01 bps because of a few tiny pairs. Before, four 0.1-SOL pairs (−285 to −521 bps) and one 0.009-SOL pair (−34.7 bps) were leftover pieces of sub-lot fills: a hedge on the 0.01 grid could not match them, so they closed later at a fixed cost on a tiny notional. With the floor on, those pieces never exist.
- Weighted by quantity, the change is small: +0.40 bps, from 1.98 to 2.38.
- The trading path is almost the same: 3 fewer fills, the same breaker trip, and the end position is 500, not 499.93.
- One day, one size, simulated fills on a REJECTED recording: mechanics evidence, not a P&L claim.

**Gates** (`gates/`):
- Gate tree: outer 0f5bd7d / core f5c69f7 plus only this order's diff (`sor_tree24`).
- Tests (`gates/test_files.txt`, 79 files, `-n 4`): 2822 passed, 1 failed, 2 skipped, 13 xfailed. The failure is `test_live_feed_a9.py::RecorderCloseWorker::test_a_rotation_no_longer_blocks_the_feed_path_with_full_windows`, a recorder timing test under load; alone on the same tree 33/33 pass (`gates/tests_a9_alone.out`).
- v1_18 3h identity: 26/26 equal. G0 PASS (31/31). G1/G3 not run.

## Not committed
- `before_100/` and `after_100/` (19 MB each, the full run outputs) stay on the Mac only, as with the day29 runs. The logs, `cmp_before_after_100.json` and the gate files are committed.

## Added in this order

- New files:
  - `out/integration/v1_20_lot_floor_7dec/RESULTS.md` (this file);
  - `run.sh` (the run wrapper);
  - `cmp_before_after_100.json` (aggregates);
  - `gates/` (gate script and outputs).
- New source files, classes, functions: none.
