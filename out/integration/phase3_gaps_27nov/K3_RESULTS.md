# K3: OKX v5 SWAP demo trading in the core (27 Nov, built on the owner's typed "yes, global")

**Built: K3_PLAN.md sections 2 to 5 (the OKX venue layer). NOT built: the three-venue session (section 6); a session that lists a hedge venue is refused at start.** **OFF everywhere:** nothing trades on OKX unless a config lists it, and v1_18 is unchanged.
- **Plan rows NOT built, each blocked by the session refusal, decision 7 or decision 9:**
  - the `time_integrity` start check for OKX;
  - the OKX rows in `fees.py` at start-up;
  - the OKX adapter and stream in `cli.py`;
  - the outer `new_backtest/config.py` and `session_replay.py` OKX venue spec;
  - the `contract_master` demo rows.
- **So K3 cannot place an OKX order from any session yet.**
- No demo order was sent, no key was used, no OKX host was contacted, and no VM run took place. Nothing is committed.
- Region: **global** (owner, 27 Nov). Only `www.okx.com` (REST) and `wspap.okx.com` (websocket) are allowed. The EEA and US hosts are not listed.
- No new source file. One new test file, `tests/test_okx_demo_k3.py`.

## Owner decisions
| # | Decision | Status |
|---|---|---|
| 1 | Region | **global** (owner) |
| 2 | Margin mode | cross (built as proposed; `tdMode` cross, isolated allowed by setting) |
| 3 | Hedge-only | built as proposed: IOC/FOK limit and market, reduce-only, cancel, query. Post-only, resting orders and amends are refused with nothing sent |
| 4 | Config shape | built as proposed: a separate `strategy.hedge_venues` list (`venues` unchanged) |
| 5 | `close_reservation` for a split profile | **OPEN.** No split profile was made, so there is no G4 |
| 6 | Build | yes (owner) |
| 7 | Who closes the OKX position | **OPEN.** Because of it, a session that lists a hedge venue is refused at start (below) |
| 8 | REST host rule | built as proposed: the two-part rule |
| 9 | Keyless demo instruments call | **not approved, not made.** The instrument rules come from config |

## What runs now (fakes only)
- **`testnet.OkxV5SwapDemoTransport`** (`TRANSPORTS[("OKX", "linear")]`):
  - **Host rule (decision 8):** the REST host `www.okx.com` is in `OKX_DEMO_REST_HOSTS`, never in `TESTNET_HOSTS`. `_send` is the only way out: it refuses a request without `x-simulated-trading: 1`, or to any other host, before connecting.
  - **Signing:** Base64(HMAC-SHA256(secret, ISO-8601 ms timestamp + METHOD + path?query + body)), plus `OK-ACCESS-KEY` and `OK-ACCESS-PASSPHRASE`.
  - **Sizes:** base units become contracts in one place (`adapters.okx_base_to_contracts`). An order off the lot, under the minimum or off the tick is refused before sending (`instrument_check:`). Every quantity reported back is in base units.
  - **Client id:** `clOrdId` is the core UUID's 32 hex digits (`okx_client_order_id` / `okx_order_id_of`, a 1:1 map). A non-UUID id is refused.
  - **Refusals** are written as `okx <sCode>: <sMsg>`, so the one classifier reads them.
  - **No answer** (HTTP 5xx, a transport error, or code 50004 under the old `okx_demo.py`'s rule) raises, so the OMS queries the order and never resends it.
  - **Cancel** never interprets a cancel code: it reads the order afterwards. A refused cancel of a live order raises (cancel again).
  - **Query:** "not found" (51603, or no row) raises, as on Bybit, because absence is not proof.
  - **Account, read-only:**
    - `verify_account`: net mode, an account level that can trade SWAP, the margin mode equal to the sent `tdMode`, and the leverage when the profile names one;
    - `account_fee_rate`: `/api/v5/account/trade-fee` via `makerU`/`takerU`, negated so a positive number is a cost;
    - `account_rules`: the tier ladder is UNKNOWN and listed as such;
    - `account_snapshot`: pending orders, order history and fills, keyed by the core id, plus the net position in base units. A restart gap longer than 3 days is refused (fills are kept 3 days).
  - **Fees:** neither the order's nor a fill's `fee` is passed on as the venue fee (its sign and scope are unverified on demo), so the account's rate applies.
- **Keys:**
  - The environment variables are `OKX_DEMO_API_KEY`, `OKX_DEMO_API_SECRET` and `OKX_DEMO_PASSPHRASE`, read as `key:secret:passphrase` and split on the first two colons only (`split_secret_okx`).
  - Bybit and Binance keep `split_secret` unchanged.
  - A missing variable is named, never its value.
- **`venue_semantics_perp`:** an OKX market (`okx_swap`), all rows `spec`:
  - the states live, partially_filled, filled, canceled and mmp_canceled;
  - the codes 50011 (rate limit, retryable), 50102 (timestamp), 51000 (parameter) and 60009 (login);
  - every other OKX code is unclassified, so it is not retried (fail closed);
  - the `okx <code>:` text is read only when the adapter names OKX (`oms._market_for` now does).
- **`private_stream`:**
  - **`parse_okx`:** the `orders` channel, with `accFillSz` (cumulative, in contracts) converted to base. There is no sequence field, so the connection-level gap rule applies. An instrument without a contract value is ignored and counted.
  - **The router:** knows OKX, through `okx_contract_values`.
  - **`OkxPrivateStream`:**
    - logs in with epoch seconds, signing `GET/users/self/verify`;
    - subscribes to `orders` for SWAP and one instId;
    - sends a text `ping` every 20 s and needs a `pong` within 10 s;
    - a refusal (60009) is DOWN.
  - **Hosts:** the demo private host `wspap.okx.com` is allow-listed; the mainnet private hosts are refused before connecting.
- **`live_feed`:** `okx_demo=True` reads OKX's book and trades from the demo public host. Demo and mainnet hosts are never mixed: the demo setting refuses mainnet, and the K1 mainnet reader refuses demo.
- **`capabilities` / `rate_limits`:** an OKX PERP row (hedge-only), with place, cancel and order-details limits of 60 per 2 s each. Buckets exist only for a session that lists OKX.
- **`strategy.hedge_venues` (config, decision 4):**
  - Validated at load: distinct, not a strategy venue, has an instrument row, holds capital.
  - The D4 split check counts hedge venues.
  - **`TradingSession` refuses a non-empty list at start** (`HEDGE_VENUES_NOT_WIRED`), before anything is built.
- **The testnet command** refuses OKX as a strategy venue.

## Changes beyond the plan, named for the owner
1. **A session that lists a hedge venue is refused at start.** About 40 per-venue paths in `session.py` and `paper_live.py` still read the strategy's two venues only, so a third venue would trade without them (fail open):
   - books and the book gate;
   - latency;
   - margin and risk;
   - the start-up account, fee, tier and clock checks;
   - restart reconciliation;
   - the breaker and flatten;
   - private streams;
   - the adapter factory.

   Decision 7 is also open. **So K3 cannot place an OKX order from a session yet.** Wiring the third venue into the session is the next piece of work, together with decision 7.
2. **51000 is labelled `parameter_reject`, not "missing posSide".** 51000 is OKX's generic parameter error, and the posSide case is only the docs' example.
3. **`contract_master` was not changed.** Reading the demo instruments is venue contact (decision 9, not approved). The rules are a config input, and the transport refuses to start without them.
4. **The capabilities CLI now lists OKX PERP,** so `tests/test_capabilities.py` pins five rows instead of four.

## Tests (fakes only, no network): `tests/test_okx_demo_k3.py`, 22 tests, 25 subtests
Plan items 1 to 17 are all covered:
1. the signature;
2. the demo header, and a request without it is refused unsent;
3. the hosts: REST, stream, and public demo versus mainnet;
4. the `clOrdId` map;
5. contracts, lot, minimum and tick refused before sending;
6. IOC filled, partly filled then cancelled, and unfilled (`ioc_expired_unfilled`);
7. reduce-only and market;
8. cancel, query found, not found and ambiguous;
9. the codes through `classify_reject` with `OMS._market_for`;
10. a D4 split with OKX as a hedge venue: `orders` messages in contracts are booked once, in base units, on a real OMS;
11. drop, then GAP with the live OKX piece queried, then UP;
12. a foreign `clOrdId` is counted, never ingested;
13. the restart snapshot, plus the 3-day refusal and the long/short refusal;
14. `verify_account` refusals;
15. the fee rate;
16. the three environment names, the colon in the passphrase, and two-part venues unchanged;
17. `hedge_venues`: load validation, the split check accepts OKX when listed and refuses it when not, and the session refuses at start.

Plus: hedge-only refusals, the testnet command refusing OKX, and the async client (login OK and refused, the subscribe body, no secret in any output, a missing pong).

## Gates (one set, `gates_k3_okx/`)
- **G1:** full pytest, 4,317 passed, 93 failed + 1 collection error = 94 against the baseline of 93.
  - The **one new failure** was `test_paper_queue_sim.py::TestnetCommand::test_the_default_source_is_environment_variables...`. It expected EVERY name in `TESTNET_KEY_ENV` in the refusal, but OKX is not a venue of that session, so its names are rightly not asked for.
  - The test now names the session's venues. That test class was rerun: 6 passed.
  - **Measured: 94, with one new failure, which is fixed and its class passes.** The full suite was NOT rerun, so the count after the fix is not measured.
- **G0:** file hashes **PASS** (31/31).
- **Identity: NOT equal to the pinned baselines, and K3 is not the cause.** G3 differs in 4 of 14 files; the v1_18 3-hour switch-off identity in 4 of 26.
  - **A/B on today's inputs:** the D4 gate's frozen source (core 7d670b1, before K3) was rerun now on the same recording.
    - It differs from the same baselines in the same files.
    - It is **byte-equal to the K3 runs: G3 14/14, v1_18 26/26** (`gates_k3_okx/ab/compare_*.json`).
    - So K3 changes nothing in a replay.
  - **The cause is an input change outside this session:**
    - Every file and folder of the 29 Oct recording (`data/live_sessions/solusdt/2026-10-29/.../e9b81728...`) has a change time (ctime) of **27 Nov 14:12:25 local**, while contents and modification times are unchanged. The `derivatives.jsonl.gz` files were created 12 Nov.
    - Since then the replay READS the `derivatives` files: the v1_18 3-hour run has 636 inputs, 159 of them `derivatives.jsonl.gz`, against 477 before. G3 reads 5,808.
    - So the margin marks now come from the recorded derivatives stream: `MARK_FROM_MID` ticks fell from 809,026 to 4 in G3, and the funding prediction now has a mark price.
    - The first signal moves by 0.001 (buy price 100.573 to 100.572).
    - **No command in this session's transcript touched `data/`.** It made no tool call at all between 08:00 and 09:30 UTC (14:12 IST = 08:42 UTC).
    - Who changed the recording, and how, is not known here. A permission or attribute change is the likely one, since a plain copy would give new creation times.
  - **Project-wide, not only K3:**
    - Every 29 Oct replay and identity gate from now on differs from the pinned baselines.
    - `out/integration/day1/run_day.py`'s labels ("funding not included (no derivatives files locally); mark = mid") are now WRONG for every new 29 Oct run. Not edited here: the owner's call.
    - **Earlier results stand:** the D4 gates (26 Nov), the A2 runs and the C4 run (on the VM's own data) ran before 14:12 or on another copy.
  - **Owner decision (28 Nov): "Intended, re-pin".** The new baselines are `out/integration/identity_baselines_28nov/` (see its PIN.md), made from the committed code (the D4 frozen source) on the recording as it is now.
  - **K3 against the new baselines: G3 14/14 equal, v1_18 3-hour 26/26 equal** (`gates_k3_okx/runs/compare_*_new_baseline_vs_k3.json`).
- **Not run:**
  - G4: no profile change.
  - Full day: everything is behind the OKX switch.
  - ON-vs-OFF: no OKX order data.
  - Any VM, demo or venue run.

## Verified, and how
- **Demo REST:** every request goes to `https://www.okx.com` with header `x-simulated-trading` (python-okx SDK `okx/consts.py`, `okx/utils.py`, read 27 Nov).
- **Signing, the login sign, the `orders` channel fields, the rate limits, the trade-fee fields and the SWAP sizes in contracts:** OKX v5 docs, EEA copy (read 27 Nov, recorded in `K3_PLAN.md`).

## NOT verified (each needs the first demo session, on the owner's typed yes)
- **The global demo websocket hosts:** `wss://wspap.okx.com:8443/ws/v5/{public,private}` come from earlier OKX docs as remembered.
  - The global docs could not be read from this host (27 Nov): okx.com failed in both the fetch agent and the built-in browser.
  - The SDK files read do not name them.
  - Only the hostname is allow-listed; the URL is a setting.
- **SOL-USDT-SWAP on demo,** and its ctVal, lotSz, minSz and tickSz.
- **Every response shape on demo:** the order, cancel, order details, trade-fee (`makerU`/`takerU` and their sign), account config (`posMode`, `acctLv`), leverage-info, orders-pending, orders-history, fills and positions, plus the paging by `after`.
- **51603** as "order does not exist", and every error code beyond the four classified ones.
- **The `orders` channel on demo:** its real fields, any sequence field, and what `fee` means.
- **The demo rate limits:** assumed equal to production.
- **What the OMS actually sends to OKX is untested end to end:** the order type and time in force of a hedge, an unwind and a flatten.
  - The transport tests use hand-built requests, and test 10 uses a fake venue.
  - So an unwind or flatten sent as LIMIT GTC would meet the hedge-only refusal unseen.
  - It needs checking when the session is wired.

## Left as found
- `new_backtest` (replay, paper setup): no OKX change. The replay recordings have two venues.
- The stale "split refused until Part D" text in `profiles.py` (see D4).

## For a commit (only on the owner's typed yes)
- **Core:** the 11 core files above.
- **Outer:**
  - `tests/test_okx_demo_k3.py`, `tests/test_capabilities.py` and `tests/test_paper_queue_sim.py`;
  - this note and `gates_k3_okx/` (PURPOSE, gate outputs, `runs/compare_*.json`).
- **Leave out:** `gates_k3_okx/snap/` (118 MB, not git-ignored) and the untracked `sim_engine/*.so`.
- **Backup:** `crypto_MFT_arb_platform/_backups/k3_okx_20261127_224616/`.
