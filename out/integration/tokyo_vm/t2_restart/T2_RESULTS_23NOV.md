# A3 T2: restart with a resting quote, Bybit testnet, 23 Nov 2026 (owner: "yes, run the T2 restart drill on testnet")

EXPLORATORY, mechanics only; testnet; counts only (no order ids, no raw responses). Keys from the Mac's Keychain, never printed. Code: core fd056d2 (fix a, fix b, the Bybit openOnly=1 read, the owner's unknown-order rule) + the drill's T2 step (`scripts/testnet_amend_drill.py --steps T2`).

## How it was run (and why not as a full session)
- The candidate strategy does not quote on the thin testnet books (T1, 22 Nov), and a real-order session on this Mac would refuse to start (no chrony clock source). So T2 runs at the OMS level with the live session's own pieces:
  - the plan store (`ParentPlanStore`, as `paper_live` keeps it);
  - the profile's session rules from `live_paper_setup` (FILL_TRIGGERED dispatch, hedge policy, maker venues, execution block);
  - the real testnet adapters;
  - `OMS.hold_new_risk_until_restart_reconciled` and `OMS.reconcile_account_after_restart`, the calls the live session makes.
- A **child process** places one arb package (maker bid on Bybit 20 ticks below the bid, 0.1 SOL, post-only; the hedge would sell on Binance after a fill), confirms it rests at the venue, then **kills itself with SIGKILL** (no handler, no cleanup).
- A **fresh process** rebuilds the session from the same plan store and reconciles against the real accounts.

## Results
| | Case 1: the quote still rests | Case 2: the quote ended while down (cancelled at the venue before the restart) |
|---|---|---|
| child killed by SIGKILL, quote resting at the venue | yes, 1 open | yes, 1 open |
| plan reloaded from the store, unreconciled at start | yes, yes | yes, yes |
| reconciliation: gate open, problems | open, none | open, none |
| plan after | ADOPTED, order ACKNOWLEDGED, still 1 open at the venue | settled: order CANCELLED, plan CLOSED, 0 open |
| orders sent by the restarted process | **0** (no second quote) | **0** |
| then | withdrawn by the new process: CANCELLED, 0 open | (nothing to do) |
| positions at the end | Bybit 0, Binance 0 | Bybit 0, Binance 0 |
| **result** | **PASS** | **PASS** |

- Case 2 is the path the Bybit `openOnly=1` fix is for: the cancelled, unfilled order exists only in Bybit's recent-closed list, and the restarted session found and settled it.

## Found while running (owner should know)
- **The first T2 attempt and one debug run TRADED on Binance testnet.** The drill's session had been built without the profile's session rules, so the OMS ran its default dispatch (DETERMINISTIC_SEQUENTIAL): the arb package's legs went out together, the Binance sell filled at once, the OMS found the residual and sent an unwind, which also filled.
  - Binance testnet: 4 filled orders, 0.4 SOL in total, position back to 0.
  - Bybit: no fill.
  - Those two runs' T2 results (both FAIL: no quote rested) are kept in `testnet_t2_restart_drill_run1_wrong_dispatch.json`.
- This was the drill's configuration, not a production path: the live testnet command always passes `live_paper_setup`'s rules (FILL_TRIGGERED). The drill now uses them, and T2 refuses to place anything unless the OMS is FILL_TRIGGERED. A single controlled quote then rested on Bybit only, and the two cases above passed.
- End state (`accounts_after_last_hour.json`): Bybit 0 open, 0 executions, position 0; Binance 0 open, position 0.

## NOT covered
- The SIGTERM half of T2 (fix b, graceful cancel and drain) needs a running live session with a resting quote: NOT RUN on the testnet (unit tests only).
- A restart of the full live-paper process (feed, book gate, the session's own trigger of the reconciliation when the books are valid): unit tests only.
- A missed maker FILL while down (the hedge sent on restart): not exercised (no fill happened).
- Mainnet.
