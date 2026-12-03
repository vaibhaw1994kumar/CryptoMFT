# Stage E: paper vs replay of its own recording (parity), finished by hand (4 Dec 2026)

## What was run

- **Paper session:** the stage E paper session on the Tokyo VM, 3 Dec, a 1-hour run.
  - Frozen code outer 41f2783 / core dd2c6b3, profile v1_19, 1 SOL, live public books with the queue simulator; no orders sent.
  - Paper ran with the dataset `mar2024`, because `batch_backtest parity` builds its paper config with it.
- **Replay:** the parity command's own replay step had stopped for want of `--dataset`. That defect is fixed in outer 9bd591d.
  - `finish_parity.py` ran the same session replay of the paper session's recording with `--dataset mar2024`, then the same `parity_report`.
  - The report says so in `finished_by_hand`.
  - The replay was paused from about 18:55 to 19:23 UTC, while the testnet session ran on the same host, and then resumed. A replay runs on recorded time, so the pause should change none of its output. This was not checked by a second run.
- **Files:** `parity_report.json` and `finish_parity.log` (in this folder). Order-level rows stay on the VM in `~/acceptance_15oct/evidence/E_paper/run/`.

## Result: DIFFERENT

| | Paper | Replay |
|---|---|---|
| Signals | 41 | 24 |
| Orders | 59 | 34 |
| Fills | 4 | 4 |
| Strategy evaluations | 183,783 | 178,543 (−2.9 %) |
| Best edge seen (bps) | 2.2612 | 2.2612 (equal) |
| Amends | 16 | 8 |
| Quote urgent cancels | 15 | 7 |

### Signals matched by time

The report compares rows by position. The replay lacks paper's first signal (at 0 s), so every later row is off by one. Matching by time instead:

| Window | Paper signals with a replay signal | Replay signals with a paper signal |
|---|---|---|
| 1 s | 23 / 41 | 22 / 24 |
| 5 s | 27 / 41 | 23 / 24 |
| 30 s | 34 / 41 | 23 / 24 |

- **The replay's signals are close to a subset of paper's.** 22 of 24 fall within 1 s of a paper signal. Paper has about 18 signals the replay does not.
- **Fills:** 4 against 4, but only 1 of the 4 lines up within 1 s on venue, side, quantity and price.
  - Paper's second pair filled 0.9 SOL; the replay's filled 1.0 SOL.
  - Prices differ by 1 to 9 ticks.

### Gates

- **Live-only, by design:** the feed-control gate closed 55 times on Binance (107.0 s) and 41 times on Bybit (76.3 s) in paper, and 0 times in the replay. The replay does not reproduce the live service's feed-control verdicts. These closures can only remove paper signals, so they do not explain paper's extra ones.
- **Feed-health windows:**
  - the same counts on Bybit book and trade, and on Binance trade;
  - Binance book: 44 in paper against 42 in the replay;
  - window edges differ by up to 0.43 s (Bybit book) and 0.40 s (Bybit trade);
  - closed time within 11 s of each other on every stream.
- **Clock-offset limit:** closed twice in paper (0.054 s), never in the replay.

## Verdicts

- **NOT PROVEN: paper and replay make the same decisions.** In 1 hour, paper fired 41 signals and the replay 24.
  - The replay's signals almost all occur in paper at the same second, but paper finds about 18 more.
  - The extra signals are not explained by the live-only gates. Those only close paper, never open it.
  - **Likely cause (NOT PROVEN):** paper evaluates live books at receive time, and the replay rebuilds them from the recording. Feed-health window edges differ by up to 0.4 s, and evaluations differ by 2.9 %.
  - A row-by-row look at the first paper-only signal (0 s) would settle whether the replay's book there was still syncing at the session start.
- **PROVEN:** the parity command now reaches its report (outer 9bd591d, test first), and this run's report exists.
- **Not done:** the replay at the current pinned v1_19 (804fe5d: recorded truth books, cancel-time and equal-time switches ON). That paper session ran before the re-pin, so its code is outer 41f2783.
