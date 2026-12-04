# Item 5: the plan store (SQLite), how it commits and how long a commit takes on the loop (4 Dec 2026)

**Owner, 4 Dec ("WHAT IS LEFT", item 5, relayed by the coordinator):** "Plan store (SQLite): how it commits and how long a commit takes on the loop."

Read and measure only: no core code or profile was changed. Code read at core HEAD 0af3916.

## 1. How it commits (code)

**Where:** `plan_store.py`, `ParentPlanStore`.
- One SQLite file, `plan_store.sqlite`.
- It is opened with `PRAGMA journal_mode=WAL` and `PRAGMA synchronous=FULL`.
- It has three tables: `parent_plans` (the latest snapshot per plan), `plan_events` (append-only) and `session_stops`.

**One save = one transaction.** Each `save()` runs one `with connection:` block:
- it SELECTs the current version;
- it UPSERTs the plan's full JSON snapshot;
- it INSERTs one event row.

With WAL and `synchronous=FULL`, **every commit syncs the WAL file to disk.** `save_stop()` (kill switch, breaker) is the same, with one UPSERT.

**Who calls it.**
- The OMS calls `_persist` at 52 places, once at every plan change (`oms.py:589`).
- The session calls `save_stop` on breaker changes (`session.py:1309-1311`), and the OMS on kill-switch changes (`oms.py:1752`).
- All of these run synchronously on the session's event loop. That is the same loop as the feed in paper/live.

**When a store exists.** Only in a session that sends real orders: VENUE_TESTNET with venue adapters (`paper_live.py:255-257`; `<output root>/plan_store.sqlite`).
- Paper (INTERNAL_PAPER) and replay build none, so nothing here affects them.
- Today it touches the testnet drills, and live later.

**Write-ahead.** `CHILD_DISPATCH_STARTED` is saved **before** the order is sent (`oms.py` ~4060 save, ~4087 submit). This is deliberate: a restart must know an order may be at the venue. So the saves before a send add directly to that send's latency.

## 2. Measured

**Script:** `scripts/plan_store_timing.py`.
- **capture:** times every real `save` while the OMS tests that use a store run. Five test files; pytest passed; 2,465 saves; 158 plans.
- **replay:** repeats 2,000 save-shaped transactions with the captured sizes, using the store's own settings, on a fresh file.

Outputs are in `results/`; the Tokyo files are sha256-checked against the VM copies.

**Per save, Mac (capture, real plans):**

| | p50 | p90 | p99 | max |
|---|---|---|---|---|
| Whole `save()` | 0.21–0.27 ms | 0.26 ms | 0.37 ms | 1.2 ms |
| Snapshot JSON encode (part of it) | 0.06 ms | 0.10 ms | 0.16 ms | 1.1 ms |
| Snapshot size | 2.4 KB | 4.8 KB | 7.1 KB | 8.5 KB |

Saves per plan: p50 17, p90 34, max 41.

**Commit only (replay, same sizes), by disk:**

| Host | Setting | p50 | p90 | p99 | max | over 10 ms (of 2,000) |
|---|---|---|---|---|---|---|
| Mac (APFS; macOS fsync does not flush the disk cache) | FULL (as shipped) | 0.06 ms | 0.09 ms | 0.15 ms | 0.65 ms | 0 |
| **Tokyo VM (EBS), session Python 3.12, SQLite 3.40, run 1** | **FULL (as shipped)** | **1.18 ms** | 1.52 ms | **2.47 ms** | **7.8 ms** | 0 |
| Tokyo VM, run 2 | FULL | 1.19 ms | 1.43 ms | 2.44 ms | 7.7 ms | 0 |
| Tokyo VM, run 2 | NORMAL (for comparison only) | 0.04 ms | 0.06 ms | 0.15 ms | 11.2 ms | 7 |

**Saves between a maker-fill update and the hedge send.** From the captured sequences, for example `ORDER_LIFECYCLE > ORDER_STATE_UPDATE_APPLIED > PLAN_PARTIAL > HEDGE_CHAIN > HEDGE_CHAIN > CHILD_DISPATCH_STARTED`:
- **6 saves** in 12 of 15 distinct sequences;
- 5 in 2;
- 10 in 1.

These are distinct test sequences, not weighted by how often they happen in a session.

**What it adds on Tokyo, as shipped:** about **7 ms** of loop time between a fill update and its hedge send (6 × 1.2 ms), and about 15 ms when commits run at their p99. It is more in the 10-save case.
- Over a plan's life, about 17 saves × 1.2 ms ≈ 20 ms.
- These saves are spread out, except the runs of consecutive saves on one decision path, like the one above.

The Tokyo numbers had no other load on the disk from me. Another session's replays were running (CPU, load about 1).

## 3. Status

| Claim | Status |
|---|---|
| Every plan change is one SQLite transaction synced to disk (WAL, synchronous FULL), synchronously on the event loop | **PROVEN** by code |
| A store exists only in real-order sessions (testnet with adapters, live later); paper and replay are unaffected | **PROVEN** by code |
| A commit costs about 1.2 ms p50, 2.4 ms p99 and 7.8 ms max on the Tokyo disk, against 0.06 ms on the Mac | **PROVEN** (replay with real sizes, three runs) |
| About 6 commits are on the path from a maker-fill update to the hedge send, adding about 7 ms at p50 on Tokyo | **LIKELY**: sequence from the tests, costs from the replay; not timed inside a live testnet session |
| synchronous NORMAL would cut a commit to about 0.04 ms, with rare 11–16 ms checkpoint spikes, and could lose the last commits on an OS crash or power loss (not on a process crash) | **SQLite's documented behaviour plus this replay**; not a proposal |

## 4. Options (owner decisions, nothing changed)

**Decided by the owner, 5 Dec:** "leave it as it is. Measure the fill-to-hedge time once in the next testnet drill. Reopen only if the commits add over 10 ms."
- So option 1. Nothing changes in the code or in v1_21.
- **Still to do:** in the next testnet drill, measure the time from a maker-fill update to the hedge send, and the plan-store commit time within it. The drill uses keys, so it needs the owner's yes as usual. **NOT MEASURED yet.**
- The options below are kept for the record.

1. **Leave it.** About 7 ms per hedge on Tokyo, testnet and live only.
2. **Make one transaction per decision path,** not one per event: for example, from the fill update to `CHILD_DISPATCH_STARTED`. About 1.2 ms instead of about 7 ms, and the write-ahead still holds before the send. This is an OMS change.
3. **synchronous=NORMAL** in WAL. It survives a process crash. A host crash could lose the last plan events, so restart recovery would lean on venue reconciliation, which runs anyway. This is a durability choice.
4. **Move saves to a writer thread.** **Not for `CHILD_DISPATCH_STARTED`,** because the write-ahead must be durable before the send. It could take the saves that are not before a send.
