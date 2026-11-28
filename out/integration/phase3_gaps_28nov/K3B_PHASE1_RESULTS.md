# K3B phase 1: OKX as a maker venue (built 28 Nov; committed 29 Nov on the owner's typed yes: core 11dddb0, after K3 core 07a2836 / outer d274fff; not pushed)

Owner, 28 Nov, typed: "Yes, start Phase 1". Plan: `out/integration/phase3_gaps_27nov/K3B_OKX_THIRD_VENUE_PLAN.md`.
**Status:** the transport can rest, amend and cancel a post-only order on OKX demo (OKX's testnet). No OKX request has been sent. Everything OKX-specific below is from the v5 docs, so it is spec, UNVERIFIED, until the demo drill runs.

## What changed
**Core** (`crypto_MFT_arb_platform/src/crypto_stat_arb/`, on top of the uncommitted K3 build):
- **`testnet.py`, `OkxV5SwapDemoTransport`:**
  - **`submit`:**
    - The hedge-only refusal is removed (owner reversed decision 3).
    - `post_only` sends `ordType post_only`, GTC sends `limit`, IOC and FOK stay `ioc`/`fok`, and market stays `market`.
    - A market post-only, or an unknown time in force, is refused before sending.
    - A resting order settles as soon as the venue shows it `live`, as on Bybit.
  - **A post-only OKX cancels at the submit with no fill:**
    - It is reported REJECTED with the order's `state`, `cancelSource` and `cancelSourceReason` quoted.
    - It stays UNCLASSIFIED (not called `postonly_reject`) until a demo order shows the real field.
  - **`amend` (new), REPLACE to `POST /api/v5/trade/amend-order`:**
    - The request carries the root `clOrdId`, `newSz` (the new TOTAL size in contracts) and `newPx`. Lot, minimum and tick are checked before sending.
    - **Outcomes:**
      - The venue shows the new price: REPLACED plus the order live. The replacement id becomes an alias, with its base in BASE units.
      - Refused (any non-zero sCode): `amend rejected, order unchanged: okx <code>: ...`. No OKX amend code is interpreted.
      - Ended: `amend_ended_events`, with reason UNKNOWN and the end fields quoted.
      - Not shown yet: AMEND_ACCEPTED.
      - 50004 or HTTP 5xx: the transport raises, and the OMS queries instead.
  - **Helpers:** `_order_row`, `_tick_check`, `_end_fields`.
  - **Refusal text:** the testnet command still refuses OKX, now saying "not wired as a session venue yet (K3B phase 2)".
- **`venue_semantics_perp.py`:**
  - A stream `canceled` on an OKX `post_only` order, with no fill and no cancel from us, is NOT mapped.
  - So the stream router owes a REST query instead of booking it as a normal cancel (fail closed, as Binance's `gtx_not_ours`).
- **`capabilities.py`:**
  - OKX PERP gains GTC and the `amend-order` limit (60 per 2 s, documented).
  - The adapter row: `post_only=True`, `replace=True`, time in force GTC/IOC/FOK.
- **`rate_limits.py`:** `("OKX", "/api/v5/trade/amend-order"): {REPLACE: 1}`.
- **`session.py`:** a comment only. The `hedge_venues` start refusal stays until phase 2.

**Outer:**
- **`tests/test_okx_demo_k3.py`:** 31 tests in all.
  - The hedge-only test is replaced, by owner direction. It now tests that post-only and GTC orders rest, and that a market post-only or a GTD order is refused unsent.
  - New tests:
    - a post-only cancelled at the submit, with cancelSource quoted and unclassified;
    - `OkxAmend` (5): the root id, newSz in contracts, fills netted in base; refused, unseen, ended and ambiguous amends; off-lot and off-tick amends sent nothing; the stream rule; the capability tables;
    - `OkxMakerThroughTheOms` (2): the real OMS rests a post-only maker on OKX, amends it (the S0 path), books a fill once in base and cancels by the root id. An amend the venue ends leaves no live order and no second place. This closes the K3 gap "OMS-sent order types for OKX untested end to end".
    - `OkxDemoDrillOnAFake` (1): the whole demo drill on a fake OKX. It ends flat, nothing is left open, and no key or order id is in the report.
- **`scripts/testnet_amend_drill.py`:** `--steps OKX` (`step_okx`) is the OKX demo drill. It is a new mode of the existing drill, not a new file.

**Backups:** `crypto_MFT_arb_platform/_backups/k3b_phase1_20261128_225004/`. They hold the K3-only state of every touched file and `core_k3_only.diff`, so K3 and phase 1 can be committed apart.

## The demo drill (built, NOT run: it needs the keys and the owner's typed yes)
- **Command,** from `crypto_MFT_arb_platform/`, with the keys in `~/.cmft_okx_demo.env` (chmod 600):
  `zsh -c 'set -a; source ~/.cmft_okx_demo.env; set +a; python3.12 scripts/testnet_amend_drill.py ../out/integration/phase3_gaps_28nov/okx_drill --steps OKX'`
- **Safety:**
  - It runs on the demo host only, with the demo header checked twice.
  - At most 8 orders are placed; a further place is refused unsent.
  - The keys are read per request and wiped.
  - The report holds aggregates only.
- **Steps:**
  - **S0:** the public instruments call for SOL-USDT-SWAP (ctVal, lot, minimum, tick), observed on demo.
  - **S1:** the account check (net mode, account level, cross) and the fee rate. If either fails, no order is sent.
  - **S2:** one IOC buy at the minimum size, about 5 ticks through the ask, then a reduce-only IOC close.
  - **S3:** a post-only buy 20 ticks under the bid, an amend one tick up, then a cancel.
  - **S4:** a post-only buy at the ask. The venue should cancel it, and its cancelSource is recorded.
  - **S5:** a post-only amended to a crossing price (recorded).
  - **Cleanup:** every drill order is cancelled and any position is closed reduce-only.
- **Stream:** the OKX private `orders` stream runs throughout. The report gives its login and the states per step.
- **What it turns from spec into observed:** the post-only cancelSource, the amend answers, the stream states, the ctVal, and reduce-only acceptance.

## Gates (one set, `out/integration/phase3_gaps_28nov/gates_k3b_phase1/`)
All gates PASS (28 Nov):
- **G1, the full suite:** 4,326 passed, 92 failed, 1 error, 4 skipped, 11 xfailed, 18 min. That is unchanged from the baseline: 93 failures and errors, none new, none fixed (`g1_compare.txt`).
  - The drill test and the `--steps OKX` drill code were added after G1 collected its tests. So the OKX file and the five test files that import the drill script were rerun afterwards: 263 passed.
- **G3 (v1_9 identity):** equal to `identity_baselines_28nov`, 14/14 files.
- **v1_18 3-hour switch-off identity:** equal, 26/26 files.
- **G0:** PASS 31/31.
- The snapshot `gates_k3b_phase1/snap/` (128 MB) is NOT to commit.

## Changes after the gate set (review findings, 28 Nov)
- **The drill keeps its evidence:** each step's row is built as it goes, and an error is added to the row instead of replacing it.
  - S4 handles both answers: OKX refusing a crossing post-only on the place request (the sCode is kept, no query is made), or OKX cancelling it after accepting it.
- **The drill touches only what it opened:**
  - An account that already holds SOL-USDT-SWAP is refused at S1, and nothing is placed.
  - The cleanup flattens only when the account was flat at S1 and the drill placed orders.
  - A test caught the first version closing a position the drill had not opened: the early return still ran the cleanup.
- **`private_stream.py`, the router, OKX only:**
  - A stream `canceled` for an OKX order the OMS already holds as ended counts as known. That covers our REST cancel confirmed first, or the submit's settle having seen the end.
  - Without this, every normal OKX withdrawal raised `PRIVATE_STREAM_QUERY_OWED` with an alarm. A router test on a real OMS showed it.
  - A post-only the venue ends while it is still live for us is still not booked as our cancel; a query is owed.
  - Bybit and Binance keep the old rule.
- **Tests:** `test_okx_demo_k3.py` now has 34 tests, adding two drill fakes and the router test.
  - The nine test files that touch the stream router or the drill were rerun: 308 passed. None of them failed in G1.
  - G1, G3 and v1_18 were not rerun. The router change is in the live stream path only (`new_backtest` does not import it), and the drill is a script.

## Not done in phase 1
- **The session:** OKX is still refused as a session venue (phase 2 is the N-venue session).
- **OKX websocket order entry:** order entry stays REST (plan question 2).
- **Verification:** no OKX field or code is verified; that waits for the drill.
