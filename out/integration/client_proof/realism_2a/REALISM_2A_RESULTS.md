# Sprint 2a: the two realism switches on 3 Dec, the accepted day (4 Dec 2026)

The owner's order (typed 4 Dec): "Let the three-venue day finish, then run the realism switches on 3 Dec, the one accepted day."

**EXPLORATORY.** Settings:
- Profile and size: v1_19, 1 SOL clips.
- Venues: BINANCE + BYBIT only (v1_19's two venues), from the three-venue recording.
- Fees: v1_19 presets (`bybit_perp_vip5`, `binance_perp_vip9`).
- Latency: singapore.
- Funding: **not included** (no settled-rate file).

## Setup

- **Code:** frozen outer 3b407bb / core 88a9a54 on Tokyo (`~/client_proof/realism_2a/code_3b407bb_88a9a54`, sha256 checked).
- **Recording:** `rec3v` (2 Dec 19:32:34 to 3 Dec 17:57:24 UTC), replayed whole (`minutes_limit` 1440).
  - **No signal, order or fill before 3 Dec.** All 51–55 signals and all fills fall between 3 Dec 05:51 and 16:03 UTC, inside the accepted day.
  - Same events in all four runs: 3,991,638 book, 5,115,580 trade.
  - The recording-quality check found 0 sequence gaps on both venues.
- **Script:** `run_realism.sh`. v1_19 at this code has both switches ON (804fe5d), so "each alone" takes four runs:

| Run | `session_cancel_time_basis` | `session_equal_time_policy` |
|---|---|---|
| base | OFF | OFF |
| cancel_only | ON | OFF |
| equal_only | OFF | ON |
| both (v1_19 as pinned) | ON | ON |

## Results (`full/realism_summary.json`, made by `summarise_realism.py` on the VM)

| | base | cancel_only | equal_only | both |
|---|---|---|---|---|
| Evaluations | 3,088,059 | 3,088,059 | 3,088,059 | 3,088,059 |
| Signals (file / counter) | 55 / 79 | 51 / 75 | 55 / 79 | 51 / 75 |
| Order rows: cancelled, filled, rejected | 64 / 18 / 5 | 58 / 23 / 3 | 64 / 18 / 5 | 58 / 23 / 3 |
| Fills (maker fills from trades) | 22 (11: 7 cross-before + 4 trade) | 26 (13: 7 + 6) | 22 | 26 |
| Pairs | 11 | 13 | 11 | 13 |
| Position at end | BYBIT +0.1 / BINANCE −0.1 (net flat) | 0 / 0 | as base | as cancel_only |
| Equity P&L at book mids, USDT | +0.0331 | +0.0326 | +0.0331 | +0.0326 |
| Maker markout 0.1 s / 1 s / 30 s, bps (qty-weighted) | −1.93 / +0.86 / +1.19 | −1.00 / +0.80 / +1.45 | as base | as cancel_only |
| Economics gate | FAIL: funding data missing (4 settlements) | FAIL: funding data missing (2) | as base | as cancel_only |

**Comparisons** (`compare_sessions`, in the summary's `vs_base`):
- **equal_only vs base:** equal everywhere except the manifest's settings note and settings hash.
- **both vs cancel_only:** equal everywhere except the settings note and hash (checked on the VM).

## Findings

1. **`session_equal_time_policy` changed nothing on this day.**
   - No signal, order, fill or cash differs.
   - On its own it is a no-op here, and adding it to the cancel-time switch changes nothing either.
2. **`session_cancel_time_basis` accounts for every difference.**
   - **First difference, the first pair (3 Dec 05:51:00).** The maker fill and the hedge have the same prices. The hedge's fill-message delay is 1.9 ms with the switch OFF and 0.0 with it ON, so the economic event is 1.9 ms earlier.
   - **Later pairs.** The ON run has two more pairs: 09:49:29 (Bybit buy 1.0 at 65.41) and 14:51:23 (Bybit sell 1.0 at 66.38). At 09:50:09 it has an extra 1.0 sell in the Bybit sweep. It does not have base's 16:03:01 pair (0.9 SOL).
   - **Cause: NOT TRACED.** The switch lets a cancel take effect only at the first venue event stamped at or after its effective time, as the old engine does. So a quote may stay in the book slightly longer and catch a trade. That fits the extra fills, but it is NOT PROVEN.
3. **P&L.**
   - Both are about +0.03 USDT over 11–13 pairs of about 1 SOL (maker-side notional about 700–850 USDT, so roughly +0.4 bps), effectively zero.
   - The switch moves it by −0.0005 USDT. EXPLORATORY; funding not included.
   - Short-horizon markouts are less adverse with the cancel-time switch ON (−1.00 against −1.93 bps at 0.1 s).
4. **Economics gate FAIL in all four runs, for one reason only: funding data.**
   - The missing settlements are 3 Dec 08:00 and 16:00 UTC; the runs had no `--funding-rates` file. Base has two more because it still held the 14:47 pair (1.0 SOL a leg) at 16:00; cancel_only had closed it at 14:51.
   - Nothing else failed: reconciliation agreed and recording quality had no gaps.
   - A rerun with the 3 Dec settled rates needs the funding download, which awaits the owner's yes.

## Not done

- The extra fills have not been traced to the cancel timing order by order.
- No funding.
- No rerun with `session_monotonic_clock` ON: that switch came later (c68e4c3), and this code predates it.

## Files

- `run_realism.sh`: the launcher.
- `summarise_realism.py`: the summary script.
- `full/realism_summary.json`: the summary.
- `full/<run>/`: each run's `session_manifest.json`, `economics_gate.json`, `session_recording_quality.json` and `session_s0_audit.json`.
- `full/<run>.log`: each run's log.

The other run files stay on Tokyo in `~/client_proof/realism_2a/full/`.
