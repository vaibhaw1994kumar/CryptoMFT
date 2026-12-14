# The part kept for the final C5 check (D5)

Written 2026-12-14 00:42 UTC, before any run of D0 to D4. Nothing in D0 to D4 may run on it, fit on it or look at it. What was looked at to choose it: its length, its reconnections and its number of trade messages.

**Recorded day:** 3 December 2026, SOLUSDT, Bybit and Binance, raw messages, recorded on the Tokyo host. No timing, fit or debugging of this work used that day.

| Window | Recording (on the Tokyo host) | Seconds | Length |
|---|---|---|---|
| K1 | acceptance run of 17:43 UTC | 5 to 590 | 585 s |
| K2 | fee run of 18:52 UTC | 5 to 655 | 650 s |
| K3 | parity run of 22:25 UTC | 5 to 725 | 720 s |
| K4 | parity run of 22:25 UTC | 1895 to 2645 | 750 s |

Each window is the longest stretch without a reconnection that starts at the recording's beginning, plus the longest later one. The limit on length is the reconnections.

- **Calibration part:** 8 November run 2, seconds 2 to 1370 (as before).
- **Check part used in D0 to D4:** 8 November run 2, seconds 2215 to 3265 and 1750 to 2203 (both already looked at).
- **No untouched busy part is left of 8 November:** run 2 is used up; what is left of run 1 has about 20 to 60 Bybit trade messages a minute and gave 2 or 3 replay hedges in 30 minutes.

**The check, fixed now:** live seeds 41 and 42 and replay seeds 41 and 42 in each window, both request modes. The hedges of the four windows and both seeds are put together, and that pooled table decides. Rule unchanged: in every group with at least 30 hedges on both sides, the replay's median is within 25% and its 95% level within 35% of the live run's. The tables per window are shown beside it and decide nothing. One attempt.

## Amended 2026-12-14 00:45 UTC, still before any run: the windows are trimmed

Data checks only (no session was run on any of it). The first windows ended on a reconnection, and two held a fresh book snapshot or a hole of 1.5 to 1.8 seconds. These replace them:

| Window | Recording | Seconds | Length |
|---|---|---|---|
| K1 | acceptance run, 17:43 UTC | 5 to 580 | 575 s |
| K2 | fee run, 18:52 UTC | 5 to 645 | 640 s |
| K3 | parity run, 22:25 UTC | 190 to 715 | 525 s |
| K4 | parity run, 22:25 UTC | 1895 to 2225 | 330 s |
| K5 | parity run, 22:25 UTC | 2245 to 2630 | 385 s |

- Ends at least 9 seconds before each reported feed incident. Inside the windows: no reconnection, no fresh snapshot, no gap over 1 second, no message whose exchange time goes back within its stream.
- **Each window is its own session, live and in the replay:** both start fresh at the window's first second with the books as recorded, so both have the same age.
- The handling times for this check come from a new calibration run on the final code (after D4).

Raw files (folder in the home of the Tokyo host, sha256 of `wire.jsonl` or `wire.jsonl.gz`):

- `acceptance_15oct/evidence/E_paper/run/live/a2/part-000001`: `3908fac629474022bf8800dc3cba5819af48790e9ea7391c4377cce258cb1f2b`
- `acceptance_15oct/evidence/E_paper/run/live/a2/part-000002`: `151a99d9114b4373ef8c1686bb182a48a255d584a05f9cea482824afefc7d083`
- `client_proof/f_session_testnet_fees/run2/f1fees2/part-000001`: `95e0b945fa0f14c48e7b3add35ff818cfc0b51c94414d36882612017d0ce9591`
- `client_proof/f_session_testnet_fees/run2/f1fees2/part-000002`: `f4eac866e7e83d44615d4373dc865f8df7a3a703c4b3b953ec8b723c1a4a69af`
- `client_proof/parity_diag/step9/paper_fresh/live/a2/part-000001`: `bfacbc54a792c44b2ad209ceae36ea70faae57945cffde8587ef0f51add4f1d3`
- `client_proof/parity_diag/step9/paper_fresh/live/a2/part-000002`: `263fa29e6701d593f3aeed1edc1cf89ef67cd4c3f5b8323a59fe2830034b31a2`
- `client_proof/parity_diag/step9/paper_fresh/live/a2/part-000003`: `27c20df47004afdb2a86502c69567f4f66d1e26da76095a2370e7a8c9c63e873`
- `client_proof/parity_diag/step9/paper_fresh/live/a2/part-000004`: `c17e6a0f06a411d0d9cb188036a8c09294fe8918a0853e74f27bde13c8710ed0`
