# Bybit testnet: where a cancelled, unfilled order shows up; fix for restart reconciliation (owner 23 Nov)

READ-ONLY testnet check, owner 23 Nov ("run the Bybit openOnly=1 check on testnet"). No order was sent. Keys from the Mac's Keychain (service cryptomft-testnet), never printed. Host api-testnet.bybit.com only. Records are counts only (no order ids, no raw responses): `bybit_history_check_23nov.json` (before the fix), `bybit_history_check_after_fix_23nov.json` (after). Wrapper: `run_bybit_history_check.py`.

## The question
In the 22 Nov drill, the adapter's ACCOUNT_SNAPSHOT returned 0 of the 6 Bybit orders the drill had just cancelled (post-only, 0.1 SOL, no fill, 22:06-22:08 UTC). Restart reconciliation (fix a) reads that snapshot, so on Bybit a plan whose order ended while the session was down could not be matched.

## Result, 07:00 UTC 23 Nov (8.9 h after the drill, inside Bybit's 24 h retention)
| Query | Rows | Drill's 6 orders |
|---|---|---|
| `/v5/order/realtime` (default: open orders) | 0 | 0 (correct: nothing open) |
| `/v5/order/realtime`, `openOnly=1` (recent closed orders) | 11 (9 Cancelled, 2 Filled) | **6 of 6**: Cancelled, zero fill, 0.1, PostOnly, our client id |
| `/v5/order/history`, the adapter's window | 0 | 0 |
| `/v5/order/history`, the drill's 5 minutes only | 0 | 0 |
| `/v5/order/history`, no window (venue default: last 7 days) | 2 (both Filled) | 0 |
| adapter `account_snapshot` (before the fix) | 0 orders, position 0 | 0 |

- **Cause:** not a delay and not our window. Nine hours later the testnet's order history still shows no cancelled order that never filled, in any window; it holds only the account's filled orders. The cancelled, unfilled orders are only in the recent-closed list.
- Whether mainnet behaves the same is NOT checked (no mainnet key use).

## Fix (core `testnet.py`, Bybit linear transport)
- `account_snapshot` also reads `/v5/order/realtime` with `openOnly=1` (`_recent_closed_orders`), keeps the closed orders updated since the snapshot start, and merges them with the history (the later report of an order wins, as before).
- That list holds at most the 500 most recent closed orders. When it is full and its oldest row is newer than the snapshot start, closed orders may be missing: the snapshot is REFUSED (ValueError), so the OMS keeps the restart gate closed. It is never taken as complete.
- **After the fix, 07:04 UTC:** the adapter's snapshot returns **6 orders, all CANCELLED**, 0 executions, position 0.

## Owner rule for unknown orders (23 Nov), built in core `oms.py`
- An order no plan knows holds new risk only when the venue shows it OPEN, or with any fill (the venue's own filled quantity), or with an execution.
- CANCELLED or REJECTED with no fill: reported only (ledger `RESTART_UNKNOWN_ORDER_REPORTED`, report key `unknown_closed_unfilled_reported`, counted in the session summary); it holds nothing.
- The venue position against the ledger must still agree (`venue_position_differs` still holds new risk).
- With the drill's 6 orders and a flat account, a restart now opens the gate instead of holding new risk for 24 h.

## Tests
- `test_restart_resilience.py::test_owner_rule_only_an_open_or_filled_unknown_order_holds_and_the_position_must_still_agree` (6 cases: cancelled and rejected unfilled reported; partial fill, an execution, still open, or a position that differs hold).
- `test_paper_queue_sim.py::test_owner_rule_a_closed_unfilled_order_no_plan_knows_is_reported_only` (replaces the test of the old rule).
- `test_perpetual_path.py`: the snapshot asks `openOnly=1` and drops rows older than the start; a full list that does not reach the start refuses the snapshot (new test).
- Four scripted-HTTP sequences gained the extra reply.
- Related suites: 153 passed.

## Gates
G1: **UNCHANGED** (93: 92 failed + 1 error; 4,173 passed = 4,171 + 2 new), 935 s; `g1_compare.txt`. No replay reads these paths (venue_testnet restart only), so replay identity is unaffected by construction; v1_18 unchanged (f2f2f096).

Backup: `crypto_MFT_arb_platform/_backups/restart_rule_openonly_20261123_123130/`.

## Still not verified
- A real restart on the testnet with a resting quote and an order that ended while down (T2 of A3).
- Mainnet's order history behaviour.
