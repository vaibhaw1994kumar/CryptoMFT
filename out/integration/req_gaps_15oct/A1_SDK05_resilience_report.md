# A1 (SDK05): `resilience.py` and the live path. Report first; no code changed

3 Dec 2026, order "close the 15 Oct requirement gaps", item A1. This is a read of the code only: nothing was built or run.

## What `resilience.py` offers

`RestartCoordinator` keeps its state in a local SQLite file in WAL mode with `synchronous=FULL`. It offers five things:

- **Owner lease with a fencing token.** `acquire(owner_id)` refuses with `OwnershipError` while another owner's lease is unexpired. Each acquire increments `fencing_token`, and `assert_owner` / `heartbeat` refuse a stale token.
- **Per-venue connector state with reconnect backoff:** `record_disconnect`, `reconnect_due`, `run_due_reconnects`, `mark_connected`.
- **A reconcile-before-resume gate.** `resume_after_reconciliation` needs the owner and token, every required venue CONNECTED and a clean `ReconciliationReport`. Until then, `assert_new_risk_allowed` refuses new risk.
- **Stream checkpoints** (`save_checkpoint` / `load_checkpoint`: sequence and raw_ref per stream).
- **Its own tests** in `tests/test_restart_resilience.py`. `monitoring.py` can *display* a `restart_resilience` snapshot if one is passed in.

## Who uses it

**Nobody on the live path.** No module in `src/crypto_stat_arb` or `src/new_backtest` imports it: not `session.py`, not `paper_live.py`, not `testnet.py`, not `cli.py`. The only mention is a comment in `simulation/hedge_faults.py:182` ("MODELLED restart (not the live RestartCoordinator path)").

## What the live path has instead

- **Durable plans:** `plan_store.py` (SQLite, WAL).
- **Restart reconciliation against the venue:** `testnet.py` `account_snapshot`, from the 13 Nov order. It reads open orders, fills and positions. If the history is partial, or a status is unmapped, it raises and the restart gate stays closed. Retention limits are enforced; for example, OKX keeps fills for 3 days, and a longer gap is refused.

So the **reconcile-before-resume** part already exists, in a different form. What does not exist is everything below.

## What the live path lacks without it

1. **Two sessions on one account.** Nothing stops a second process from trading the same account. There is no lease, no lock file and no fencing token anywhere in the core: a search for `flock`, `fcntl`, `O_EXCL` and lock files finds nothing. Two runners would each reconcile, then each place orders, and each would see the other's orders as unexplained.
   - **Important limit:** even if wired, `RestartCoordinator`'s lease lives in a local SQLite file. It only fences processes on **the same host using the same file**. A Mac session and a VM session on one account would not see each other.
   - An account-level guard needs a venue-side signal. Two options:
     - (a) a client-order-id prefix carrying the owner and fencing token, where any open order or fill with a different owner prefix in `account_snapshot` blocks the gate;
     - (b) a per-account lease file kept only on the production host (the Tokyo VM), with a rule that real-order sessions run only there.
2. **Strategy warm-up after restart.** The arb strategy keeps rolling state in memory only. After a restart it starts empty:
   - **Participation limit** (`participation_max` over the last 60 s of public volume): an empty window caps new quotes at zero. That is conservative: no new quote until volume accrues.
   - **Funding window** (`funding_window_s`): with no next-funding time yet (before the first derivatives tick), the window is `not_evaluable`. That is counted, **but nothing is blocked**, so a restart just before a settlement can quote inside the window until the first tick arrives.
   - **Other rolling features** (volatility windows, markout trackers): they start empty. Not audited one by one here.

   There is no explicit "warm-up complete" gate: the strategy trades as soon as books are valid and reconciliation passes.
3. **Stream checkpoints.** The recorder has its own part files and manifests. The live session does not resume from a stream position; it rebuilds books from fresh snapshots. Checkpoints are not needed for correctness there.

## Proposal: the owner decides

| Option | What | Effort | Covers |
|---|---|---|---|
| **W: wire the lease** (recommended, partly) | Behind a switch (OFF), a real-order session takes `RestartCoordinator.acquire` on a per-account file before its first order. It heartbeats each loop, refuses new risk on a lost or stale token, and keeps the existing `account_snapshot` gate as the resume condition. Add the client-order-id owner prefix (option a above), so a foreign owner's orders on the account close the gate. | medium | Two runners on one host (lease); two hosts on one account (prefix check) |
| W2: a warm-up gate | No new quotes until (i) every venue has a derivatives tick when `funding_window_s > 0`, and (ii) `participation_window_s` has elapsed since the books became valid. Behind a switch, OFF. | small | The funding-window hole after restart |
| R: retire | Move `resilience.py`, its docs and schemas, and `test_restart_resilience.py` to `discarded/<version>/`; state in the traceability table that SDK05 rests on `plan_store` + `account_snapshot` + (W) | small | Removes dead code; no protection added |

**Recommendation:** W + W2. The reconnect, backoff and checkpoint parts of `resilience.py` duplicate what `live_feed.py` already does, and can be retired. Keep only the lease and the fencing token. Nothing will be built until the owner says which.

## Not checked

- Not checked: whether `test_restart_resilience.py` still passes on current code.
- The strategy's rolling features beyond participation and the funding window were not audited one by one.
- No restart drill was run.
