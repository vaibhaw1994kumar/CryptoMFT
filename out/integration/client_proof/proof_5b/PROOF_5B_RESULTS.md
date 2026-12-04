# Proof 5b results: forced cases on testnet and demo, three venues (4 Dec 2026)

Run 1: Tokyo VM, 09:51–09:58 UTC 4 Dec, `scripts/testnet_amend_drill.py --steps P5B --fill-wait-s 240 --keys env`, frozen copy of outer 1b02abb + core a2f8ff4 in `~/cmft_p5b_20261204` (hashes verified). Profile `perp_perp_maker_taker_v1_20` with the step 12 drill overrides (three venues, `operations.testnet_three_venues` ON, `valid_pair`, fixed route per pair). Bybit testnet, Binance futures testnet, OKX demo. Owner's yes: 4 Dec ("go ahead with your recommendations", "start it here", "Yes, run it now"). It ran at normal priority beside 9 low-priority replays (owner's choice); no latency figure from it is used.

Plan and pass rules were written before the run: [PROOF_5B_PLAN.md](PROOF_5B_PLAN.md). Raw result (aggregates only, scanned: no order ids): [run1/proof_5b_drill.json](run1/proof_5b_drill.json).

**End state: every venue flat with 0 open orders after every case** (checked from the venues). No case stopped the chain.

## Case table

| # | Case | Bybit | Binance | OKX |
|---|---|---|---|---|
| 1 | place | PASS | PASS | PASS |
| 2 | cancel | PASS | PASS | PASS |
| 3 | kill switch (operator, venue 0 open, next package 0 submits) | PASS | PASS | PASS |
| 4 | rate limit (the platform's own scoped buckets; `SCOPED_RATE_LIMITED`, 0 submits reach the venue) | PASS | PASS | PASS |
| 5 | cancel on disconnect (armed 10 s, never re-armed) | **BLOCKED**: Bybit `3500716` "DCP of this UID is inactive" (institutional accounts only) | PASS, the venue cancelled after 10.9 s | PASS, the venue cancelled after 11.3 s (first confirmation of OKX cancel-all-after) |
| 6 | hedge on this venue after a real maker fill | PASS (OKX maker) | PASS (Bybit maker) | PASS (Binance maker) |
| 7 | IOC hedge rejected by the venue (forced outside the band) | PASS: `110094` classified `min_order_value_reject`, no retry (not permitted), unwind | PASS: `-4024` classified `price_band_reject`, no retry (not permitted), unwind | **FAIL**: `51006` (price limit) **unclassified**; the unwind still closed it |
| 7b | IOC retry itself | NOT PROVEN on any venue: every forced reject was one the code table does not permit a retry for, so no retry was sent (correct by the rule) | | |
| 8 | residual unwind on the maker venue, net 0 without the drill's cleanup | PASS (after the rejected hedge) | PASS (after the rejected hedge) | PASS (after the rejected hedge) |
| 9 | restart (child killed, plan reloaded, quote adopted, no second order) | PASS | PASS | PASS |
| 10 | reconcile against the venues' own orders, executions and positions (all three fetched, gate open, no problem) | PASS | PASS | PASS |

Case 6 evidence comes from the `residual_unwind` rows: the hedge filled on the mapped venue (hedge 0.1 = maker 0.1, `HEDGED -> RECONCILED`, no live child, net 0).

Case 8 evidence comes from the `hedge_ioc_retry` rows: after the venue rejected the hedge, the plan went `REJECTED -> UNWINDING -> RECONCILED` and an `UNWIND` order FILLED 0.1 on the maker venue; every venue flat before the drill's cleanup. **The forcing differs from the plan:** the planned "hedge held on a stale book" never triggered, because the drill refreshed the hedge venue's book while it waited for the maker fill (a drill fault, not a platform one), so the hedge went out normally. The pass condition (closed on the maker venue by the unwind path, net 0 without cleanup) is met through the rejected-hedge path instead.

## Findings

1. **The two OKX codes seen here are not in the venue code table** (`venue_semantics_perp.py` has four OKX reject codes, all from the docs and never seen on an order: 50011, 50102, 51000, 60009). `51006` (order price outside the price limit) and `51169` (no position to reduce) came back `unclassified`. Fail-safe here (no retry, unwind), but a gap for an OKX hedge venue.
2. **The unwind first sends a reduce-only order on the HEDGE venue, where there is no position**, before the unwind on the maker venue. All three venues rejected it (Binance `-2022`, Bybit `110017`, OKX `51169`). Harmless in this run (net 0, no ghost), but it is one wasted order per rejected hedge and an extra reject. **Traced (4 Dec): a drill setup gap, not the candidate's rule.** `OMS._unwind_venues` lists the plan's two venues in `hedge_venue_priority` order (the hedge venue first here), and an unwind child is reduce-only unless `oms.close_reservation` is on (then reduce-only only where it reduces the ledger position). `close_reservation` defaults to False in the OMS; the two-venue drill `build()` sets it as the strategy shim does for v1_18+, but the three-venue `build_three()` does not, so every unwind here was reduce-only. Under the candidate's rule the order on the flat hedge venue would go out as an ordinary order instead, in effect a re-hedge after a reject the table says not to retry: a behaviour question for the owner, not tested by this proof.
3. **Bybit cancel on disconnect is BLOCKED on this account** (`DCP of this UID is inactive`), as expected for a non-institutional account.
4. **OKX cancel-all-after works on demo** with a 10 s window (was UNVERIFIED since 3 Dec).
5. Drill faults to fix before a rerun: (a) case 8 must stop refreshing the hedge book once the quote is placed (as T6 does); (b) case 7b needs a forced reject that the table permits a retry for, so the retry path itself runs.

## Not covered
- The IOC retry itself (7b), on every venue.
- Case 8 by the planned "hedge held" forcing.
- Any timing claim (loaded host).
- The candidate's `close_reservation` rule: not applied in the three-venue drill (run 1 or the rerun); every unwind here was reduce-only.
- Mainnet: never touched.

## Rerun 1 (open cases only), 4 Dec 11:35–11:51 UTC

Owner 4 Dec: "Yes, fix and rerun". Tokyo VM, frozen copy of outer 71f9045 + core cd47cd1 in `~/cmft_p5b_rerun2_20261204` (1,248 files, sha256 verified), same profile and overrides as run 1, `--fill-wait-s 240`. Pass rules: the addendum in [PROOF_5B_PLAN.md](PROOF_5B_PLAN.md), written before the rerun. Raw results (aggregates only, scanned: no order ids): `rerun1/run_a` (cases 7b and 8, all pairs) and `rerun1/run_b` (case 7, OKX as the hedge venue).

Fixes before the rerun:
- core cd47cd1: OKX rows `51006` price_band_reject and `51169` reduce_only_reject (observed in run 1), not retryable.
- outer 506881e: case 8 holds the hedge venue's book from the quote on; new case `ioc_retry` (7b); `--p5b-cases`.
- outer 71f9045: a transient venue read is retried (5 x 15 s); a failed cleanup is recorded and stops the chain.

**Two aborted launches first (11:13 and 11:14 UTC, outer 506881e).** Bybit testnet answered `/v5/order/history` with "System error. Please try again later." on and off from about 11:13 to 11:35 UTC. Both times the drill's cleanup crashed on that read and lost the result rows. The second launch left a filled pair open, Bybit +0.1 and Binance -0.1 (net 0). My first flatten closed the Binance leg and then failed on the Bybit read, which left Bybit +0.1 unhedged on testnet from about 11:28 to 11:34 UTC. It was closed at 11:34:45 with one reduce-only market sell, and all three venues were confirmed flat at 11:34:56 before this rerun. The failed logs are kept on the VM (`~/cmft_p5b_rerun_20261204/failed_bybit_syserr_*`).

**End state: every venue flat with 0 open orders after every case.** No case stopped the chain.

| # | Case | Bybit | Binance | OKX |
|---|---|---|---|---|
| 7 | IOC hedge rejected by the venue (OKX as the hedge venue only; run 1's OKX FAIL) | (run 1 PASS) | (run 1 PASS) | **NOT RUN**: no real maker fill on Binance within 240 s |
| 7b | IOC retry itself (first hedge ends unfilled, `ioc_unfilled`, retry permitted) | **PASS** (OKX maker): 2 hedge children, REJECTED then FILLED 0.1, `REJECTED -> RETRYING -> SUBMITTED -> HEDGED`, no unwind, net 0 | **ERROR**: Bybit testnet read failure mid-case (Bybit maker); nothing left open | **PASS** (Binance maker): same path, 2 hedge children, retry FILLED 0.1, no unwind, net 0 |
| 8 | residual unwind with the hedge HELD | **PASS** (Bybit maker): hedge held (`HEDGE_PENDING -> ESCALATED`, 0 hedge children), `UNWIND` FILLED 0.1 on Bybit, net 0 without cleanup | **ERROR**: Bybit testnet read failure before the preflight; nothing sent | **PASS** (OKX maker): hedge held, `UNWIND` FILLED 0.1 on OKX, net 0 without cleanup |

Case 8 now passes by the planned forcing: the hedge was never sent (held, then escalated by the residual clock) and the residual was closed on the maker venue. In both passes the first unwind child again went to the flat hedge venue reduce-only and was refused (Binance `-2022`, Bybit `110017`, now classified `reduce_only_reject`), as finding 2 says: the drill does not apply the candidate's `close_reservation`.

### Case table after run 1 and rerun 1

| # | Case | Bybit | Binance | OKX |
|---|---|---|---|---|
| 1-4 | place, cancel, kill switch, rate limit | PASS | PASS | PASS |
| 5 | cancel on disconnect | BLOCKED (DCP inactive) | PASS | PASS |
| 6 | hedge | PASS | PASS | PASS |
| 7 | IOC hedge rejected | PASS | PASS | FAIL in run 1 (`51006` unclassified; now a row, cd47cd1, test only); not rerun (no fill) |
| 7b | IOC retry | PASS | **NOT PROVEN** (Bybit outage) | PASS |
| 8 | residual unwind, hedge held | PASS | **NOT PROVEN** by the held forcing (run 1 passed it via a rejected hedge; rerun hit the Bybit outage) | PASS |
| 9-10 | restart, reconcile | PASS | PASS | PASS |

After rerun 1 these were still open: case 7 on OKX on a real order; 7b with Binance as the hedge venue; case 8 with Binance as the maker under the held forcing; Bybit DCP (needs an institutional account); the candidate's `close_reservation` rule (not applied in the three-venue drill). Reruns 2 and 3 below close all but Bybit DCP. No timing claims (loaded host).

## Reruns 2 and 3 (open items), 4 Dec 14:30–14:47 UTC

Owner 4 Dec: "fix these, except Bybit DCP". Tokyo VM, frozen copies of committed code: rerun 2 outer e50b39f + core cd47cd1 (`~/cmft_p5b_rerun3_20261204`, 914 files, sha256 verified), rerun 3 outer 33e39b1 + core cd47cd1 (`~/cmft_p5b_rerun4_20261204`, 914 files verified). Profile v1_20, `--fill-wait-s 600`. Pass rules: the rerun 2 and rerun 3 addenda in [PROOF_5B_PLAN.md](PROOF_5B_PLAN.md), written before each run. Raw results (aggregates only, scanned: no order ids): `rerun2/run_1` (7b), `rerun2/run_2` (cases 7 and 8), `rerun3/run_1` (case 8). All three venues were checked flat with 0 open orders before each launch and after every case; no case stopped the chain; no cleanup failed.

Drill fixes before these runs (each gated: targeted tests, v1_18 3h identity 26/26, G0 PASS; G1/G3 not run):
- outer e50b39f: the three-venue drill applies the candidate's `close_reservation` (v1_20: on), as the two-venue drill does; each row records the rule and every unwind child's venue and reduce-only flag; cases 7 and 8 check the flags against the rule and that no venue refuses an unwind; `--p5b-pairs`.
- outer 33e39b1: case 8's hedge book-age limit 1 ms (rerun 2 used 2 s: the Binance and OKX maker fills came within 2 s of the quote, the hedge book was still fresh, the hedge was sent and filled, so case 8 tested nothing there); a case 8 whose hedge was not held is NOT RUN, not FAIL.

| # | Case (column = hedge venue for 7/7b, maker venue for 8) | Bybit | Binance | OKX |
|---|---|---|---|---|
| 7b | IOC retry (rerun 2) | (rerun 1 PASS) | **PASS** (Bybit maker): first hedge IOC ended unfilled, `ioc_unfilled`, retry permitted; `REJECTED -> RETRYING -> SUBMITTED -> HEDGED`; retry FILLED 0.1; no unwind; net 0 | (rerun 1 PASS) |
| 7 | IOC hedge rejected, rule ON (rerun 2) | **PASS** (OKX maker): Bybit `110094` "minimum order value 5USDT" (our halved price made the notional too small), `min_order_value_reject`, no retry; unwind on Bybit, not reduce-only, FILLED 0.1; net 0 | **PASS** (Bybit maker): Binance `-4024` price limit, `price_band_reject`, no retry; unwind on Binance, not reduce-only, FILLED 0.1; net 0 | **PASS** (Binance maker), **on a real order**: OKX `51006` price limit, `price_band_reject` (core cd47cd1), no retry; unwind on OKX, not reduce-only, FILLED 0.1; net 0 |
| 8 | residual unwind, hedge HELD, rule ON (rerun 3) | **PASS**: 0 hedge children, `HEDGE_PENDING -> ESCALATED -> UNWINDING -> RECONCILED`; unwind on Binance (hedge venue), not reduce-only, FILLED 0.1; net 0 | **PASS**: same path; unwind on OKX, FILLED 0.1; net 0 | **PASS**: same path; unwind on Bybit, FILLED 0.1; net 0 |

Rerun 2's case 8 rows: Bybit maker PASS (same as rerun 3); Binance and OKX makers labelled FAIL by the old verdict, but the hedge was not held (sent and FILLED at once), so nothing was tested there: read them as NOT RUN, superseded by rerun 3. In case 7 the `hedge_result` field reads FAIL in every pair: it counts HEDGE children only, and here the maker fill was covered by the UNWIND child on the same venue; `ioc_retry_result` is the case 7 verdict.

### What the candidate's rule does (shown on real orders, not decided)

With `close_reservation` on (v1_18..v1_20), every unwind in cases 7 and 8 went FIRST to the flat hedge venue as an ordinary IOC (not reduce-only, as the rule says: it does not reduce a position there) and filled. No venue refused an unwind (rerun 1, rule off: the same child was reduce-only and refused, `-2022` / `110017`, and the residual closed on the maker venue). So, in effect:
1. **After a non-retryable hedge reject, the "unwind" is a late hedge on the same venue.** The pair stays open on both venues, net 0, for the strategy's pair close to close later (here the drill's cleanup closed it). The maker-venue reduce-only branch of the rule was never reached.
2. **In case 8 the hedge was held because the hedge venue's book was stale, yet the unwind was sent to that same venue, priced from that stale book, and filled.** The unwind path does not apply the hedge path's book-age hold.

Both are owner design questions (is a late hedge after a non-retryable reject wanted; should the unwind respect the hedge's book-age hold). This drill shows the behaviour; it changes nothing.

### Case table, final

| # | Case | Bybit | Binance | OKX |
|---|---|---|---|---|
| 1-4 | place, cancel, kill switch, rate limit | PASS | PASS | PASS |
| 5 | cancel on disconnect | BLOCKED (DCP inactive; institutional account; owner: excluded) | PASS | PASS |
| 6 | hedge | PASS | PASS | PASS |
| 7 | IOC hedge rejected | PASS | PASS | PASS (rerun 2, real order) |
| 7b | IOC retry | PASS | PASS (rerun 2) | PASS |
| 8 | residual unwind, hedge held | PASS | PASS (rerun 3) | PASS |
| 9-10 | restart, reconcile | PASS | PASS | PASS |

Cases 7 and 8 under the candidate's `close_reservation`: rerun 2 / rerun 3. Not covered: Bybit DCP; timing (loaded host: six replays ran on Tokyo during rerun 2).
