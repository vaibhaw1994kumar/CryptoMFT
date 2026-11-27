# K3: OKX trading in the core, OKX demo trading only (PLAN, not built)

Owner, 27 Nov (relayed by the coordinator), on which venue the third leg trades: "OKX, start on demo".
This is a plan only:
- no code is written;
- no demo order is sent and no key is used;
- no VM run, commit or push happens without the owner's typed yes in this chat.

## Scope, as proposed
**OKX is a HEDGE-ONLY third venue.** It takes the split hedge's pieces (D4), reduce-only unwinds, and the cancels and queries those need.
- It never rests a quote, so there is no post-only order, no amend and no S0 reprice on OKX.
- The strategy still prices the Bybit/Binance pair.
- This keeps K3 to what D4 needs (IOC limit, reduce-only, cancel, query). OKX as a resting venue would be a later step (owner decision 3).

## 1. What to take from the old `trading_platform_poc/okx_demo.py` (873 lines)
**Ported as logic into the core, never imported or copied.** The old module is REST only, SPOT cash only, on the US host. It has no websocket and no SWAP.

| Old piece | Use in K3 |
|---|---|
| `sign_okx_request`: HMAC-SHA256 of `timestamp + METHOD + requestPath + body`, Base64 | The same rule, re-written in the core transport. The docs confirm it. |
| The mandatory `x-simulated-trading: 1` header on every request | Sent on every request; a request built without it is refused in code before it is sent. |
| The endpoint allow-list (`_OKX_ENDPOINTS`) and the base-URL allow-list | The same idea, with the core's host check (section 5). |
| Env names `OKX_DEMO_API_KEY`, `OKX_DEMO_API_SECRET`, `OKX_DEMO_PASSPHRASE` | Kept, so one key set serves both stacks (section 8). |
| Endpoints: public time, instruments, place order, cancel order, order details, pending orders, fills, balance | The core's REST set, plus positions, account config and trade-fee (section 2). |
| `_okx_acknowledgement` / `_single_okx_result` (top-level `code`, per-order `sCode`/`sMsg`) | The response rules, re-written for the core's event tuples. |
| `_parse_okx_order` / `_parse_okx_trade` | Mapped to the core's `map_order_state` events and the account snapshot. |
| `_is_ambiguous_order_api_error` (a timeout or 5xx is not a reject) | The same rule as the other transports: no answer is a query, never a resend. |
| Deterministic client id, at most 32 characters, alphanumeric | The core ids are UUIDs (36 characters with hyphens). The OKX `clOrdId` is the UUID's 32 hex digits, a 1:1 map kept in the transport (as the Bybit amend aliases are). |
| SPOT `cash` guard, `us.okx.com` host | Not used: K3 is SWAP, cross (or isolated) margin, and the host is the owner's region (decision 1). |

## 2. Core files that change (no new source file is needed)
| File | Change |
|---|---|
| `testnet.py` | `OkxV5SwapDemoTransport(VenueTestnetTransport)`.<br>Actions: submit (IOC limit, reduce-only), cancel, query, `account_snapshot` (pending orders, order history, fills, positions), `account_fee_rate` (`/api/v5/account/trade-fee`, instFamily SOL-USDT), `account_rules`, `verify_account`.<br>`TRANSPORTS[("OKX", "linear")]`.<br>**The OKX demo REST host does NOT join `TESTNET_HOSTS`**, which guards every testnet transport. The demo REST host is also the mainnet host, so OKX gets its own `OKX_DEMO_REST_HOSTS`, checked only by this transport; section 5 explains why.<br>`TESTNET_KEY_ENV["OKX"]` takes three names; `split_secret` and `EnvironmentTestnetSecretManager` learn a third part, the passphrase (today the secret is `key:secret`). The secret is split on the FIRST TWO colons only, because a passphrase may contain a colon.<br>Amend is refused (the base class rule). |
| `live_feed.py` | OKX's book and trades for a demo session come from the **demo public channel**. Today's Bybit and Binance testnet sessions read their testnet public feeds (`stream-testnet.bybit.com`, `fstream.binancefuture.com`), never mainnet, because demo orders execute on the demo book. The K1 host allow-list (`ws`, `wseea`, `wsus`.okx.com, mainnet) gains the region's demo public host, allowed only with a demo setting. With mainnet OKX prices, a split piece's planned price and its touch_slack cap would come from another market than the one it fills on. |
| `private_stream.py` | `OkxPrivateStream(_StreamClient)` and `parse_okx`: login (section 3), subscribe `orders` with instType SWAP and instId SOL-USDT-SWAP, text `ping` every 20 s, `pong` within 10 s. `STREAM_HOSTS` gains the demo private host. |
| `venue_semantics_perp.py` | An OKX market (`okx_swap`): the state map (live, partially_filled, filled, canceled, mmp_canceled) and the reject table (section 4). |
| `oms.py` | `_market_for` learns `okx` (it returns None today, so every OKX reject would be unclassified). Nothing else. |
| `adapters.py` | `okx_base_to_contracts`, the one place base becomes contracts for an order, beside the existing `okx_contracts_to_base`. |
| `contract_master.py` | The OKX row (exists since K1) read from the **demo** public instruments. The docs say instrument codes may differ between production and demo. |
| `fees.py` | The OKX fee rows come from `account_fee_rate` at start; none are typed in. |
| `rate_limits.py` | OKX scopes: place, cancel and amend 60 per 2 s each per (user, instrument); order details 60 per 2 s; trade-fee 5 per 2 s; set-position-mode 5 per 2 s. |
| `time_integrity.py` | The OKX server-time probe exists (report-only). It is added to the start checks: a signed request more than 30 s off is refused by OKX (50102). |
| `config.py` / `session.py` | The three-venue session (section 6). |
| `cli.py` | `venue_testnet` builds the OKX adapter and stream when a config lists OKX. |
| outer `new_backtest/config.py`, `session_replay.py` (`live_paper_setup`) | The OKX venue spec (fees from the account, latency `singapore`, not tuned) and the third venue in the paper and testnet setup. |
| tests | `test_testnet*.py`, `test_private_stream*.py`, `test_venue_semantics*.py`, `test_contract_master.py`, `test_phase3.py`. Fakes only. |

## 3. Private order updates (the `orders` channel)
- **Login:**
  - `{"op":"login","args":[{"apiKey","passphrase","timestamp","sign"}]}` where `timestamp` is epoch SECONDS and `sign = Base64(HMAC_SHA256(ts + "GET" + "/users/self/verify", secret))`;
  - success: `event login, code 0`; refusal `60009`, which is a DOWN state, never retried in a loop.
- **The `orders` channel carries the fills:** `ordId, clOrdId, state, accFillSz` (cumulative), `fillSz, fillPx, tradeId, fee` (negative = charged), `feeCcy, uTime, cTime`.
  - **No separate fills channel was found in the docs**, so none is used.
  - The channel does not push on first subscribe; every live order is queried once at UP (as on reconnect).
- **Same rules as Bybit and Binance (the router does not change):**
  - update_id = stable_id(venue, order, status, reason, cumulative, venue time);
  - the fill is the MAX cumulative over stream and REST;
  - a client id that no OMS order has is counted, never ingested;
  - the doorbell rule: a message that cannot be applied with certainty means an immediate REST query.
- **Sizes:** `accFillSz` is in CONTRACTS. It is converted to base in one place before the router sees it, so a fill is never booked in contracts.
- **Fee:** the meaning of the channel's `fee` field (per fill or cumulative) is UNVERIFIED; the docs text read did not define it. Until a demo message shows it, the stream's fee is not used and the account's rate applies (as on the query path).
- **Gap rule:** **no sequence number was found for the `orders` channel.** The gap rule is the connection-level one already used for Binance:
  - any drop is DOWN, and new risk on OKX is refused;
  - on reconnect every live OKX order is queried;
  - GAP lasts until each query has answered; then UP.

## 4. Reject classification, contracts, minimums, restart, clock
- **Rejects.** The docs' error-code section could not be read. Codes seen verbatim:
  - 50011 rate limit: retryable;
  - 50102 timestamp: not retryable, the clock check;
  - 51000 missing posSide: not retryable, a configuration error;
  - 60009 login.
  - Everything else is `unclassified` (not retryable, fail closed) until the codes are confirmed. A demo run would show the real texts, as T8 did for Bybit and Binance.
  - **Post-only is not an error on OKX:** the order is cancelled instead. K3 sends no post-only, so this only matters later.
- **Contracts.**
  - An order's `sz` = base ÷ `ctVal`. It must be a whole number of `lotSz` and at least `minSz`; otherwise the order is refused before sending (`instrument_check`, as today).
  - The split already puts every piece on the venue's lot and minimum. The OKX row carries them in BASE units (`okx_base_units`, K1), so the split needs no OKX special case.
  - Price is on `tickSz`.
- **Position mode and margin:**
  - net mode, so `posSide` is omitted or `net`, and reduce-only works as on the other venues;
  - `tdMode` cross (or isolated, decision 2).
  - `verify_account` READS `account/config` (posMode) and the leverage info and refuses a wrong account. Nothing sets the account by code, as for Bybit and Binance; the owner sets it once in OKX demo.
- **Restart reconciliation (`account_snapshot`).** It covers:
  - pending orders;
  - orders history (`/api/v5/trade/orders-history`, last 7 days);
  - fills (`/api/v5/trade/fills`, last 3 days; `fills-history` beyond);
  - positions (`/api/v5/account/positions`);
  - all through the existing per-venue reconciliation.
  - A restart gap longer than OKX keeps is refused, as today (`RESTART_GAP_EXCEEDS_LOOKBACK`).
- **Clock:**
  - the timestamp signed is the host clock, ISO-8601 with milliseconds for REST and seconds for the websocket login;
  - the start check runs the OKX server-time probe, and an offset over a set bound refuses the start (the bound is ASSUMED, 1 s; OKX's limit is 30 s).

## 5. Host allow-list (demo only)
- **DEVIATION from the request "a mainnet OKX trading host is refused before any connection":** this cannot hold for REST as written.
  - OKX demo REST uses the region's PRODUCTION REST host; only the header `x-simulated-trading: 1` makes a request demo.
  - The substitute is two parts: (a) the host is in `OKX_DEMO_REST_HOSTS`, checked only by the OKX transport; and (b) the transport cannot build or send a request without the header. A test pins both.
  - The websocket side does keep the rule: demo hosts differ from mainnet, and mainnet private hosts are refused before connecting.
- **WebSocket:** only the region's demo hosts.
  - Read in the docs (the EEA copy): `wss://wseeapap.okx.com/ws/v5/{public,private,business}`.
  - The global demo hosts (`wss://wspap.okx.com:8443/ws/v5/...`, with a `brokerId` parameter) are UNVERIFIED: that docs page did not load.
  - The mainnet hosts (`ws.okx.com`, `wseea.okx.com`, `wsus.okx.com`, the K1 public ones) are refused for the private stream.
- `check_stream_url` and the transport refuse anything else before a socket or request is opened.

## 6. The three-venue session (D4 split, K2 shadow)
- **Today:** `AppConfig.venues` is typed for two venues, `live_paper_setup` builds two, and D4's start check refuses split without a third.
- **Proposal: a separate `hedge_venues` list in the session config**, without widening `venues` (the strategy's pair stays as it is). Each hedge venue gets:
  - a book and trades from `live_feed.py` (OKX public, K1);
  - capital, an instrument row, a margin section and risk limits;
  - a testnet/demo adapter (`cli.py`) and a private stream;
  - a place in `_check_split_venues`, which then accepts it.
- **What else is missing to run split on Bybit testnet + Binance testnet + OKX demo:**
  1. K3 itself (sections 2 to 5).
  2. The hedge-venue session config above, and its tests.
  3. **A split profile.** It needs `execution.routing.split` with BINANCE and OKX as hedge venues when Bybit rests, `close_reservation` false (refused with split, D4), and a touch-based cap. From v1_18 this means an owner decision on `close_reservation`. The new profile is a G4 item.
  4. **Three different markets.** Bybit testnet, Binance testnet and OKX demo are separate simulated markets with their own prices, so a split's "cheapest venue" across them shows the MECHANICS only. No cost or P&L figure from such a run means anything.
  5. **Funding:** OKX demo needs USDT in the trading account and the margin and leverage settings, done once by the owner.
  6. **Nothing closes the OKX position yet.**
     - With OKX hedge-only, split pieces build a short or long position on OKX.
     - The strategy's closing quotes (close pairs) read only the opportunity's two venues; a closing plan's hedge stays on the fixed venue (D4); and split is refused with `close_reservation`.
     - So OKX inventory grows with every split fill. What the breaker flatten and a session-end flatten do with a third venue's position has NOT been checked.
     - A run longer than a few fills needs a rule here. Owner decision 7, for example a closing plan whose hedge reduces the split venues' positions first, or a flatten of OKX at session end.
- **K2 shadow:** the same hedge-venue config lets `routing.mode: shadow` count route choices with OKX as a candidate. Observation only.

## 7. Tests (fakes only, no network), then one gate set
Fake OKX REST and websocket with scripted answers:
1. The signature on a known vector.
2. Every request carries `x-simulated-trading: 1`; one without it cannot be built.
3. A mainnet or unknown host is refused before connecting (REST and stream).
4. `clOrdId` mapping: UUID to 32 hex digits and back.
5. Base-to-contract sizes; a size off the lot or under the minimum is refused before sending.
6. Submit: an IOC limit filled, partly filled, then cancelled.
7. Reduce-only.
8. Cancel; and query found, not found, ambiguous.
9. Reject codes 50011 (retried) and 51000; an unknown code is unclassified.
10. Websocket login OK and refused; `orders` messages (a partial, then a fill, in contracts, booked once in base).
11. A drop, then GAP with the live orders queried, then UP.
12. A foreign client id is counted, not ingested.
13. Restart reconciliation from a scripted `account_snapshot`.
14. `verify_account` refuses long/short mode and the wrong margin mode.
15. The fee rate comes from the fake trade-fee endpoint.
16. Three environment variable names; a missing one refuses before any request (names only in the message).
17. The hedge-venue session: split accepted with OKX listed, refused without it.

**Gates:** G1 (full pytest and `compare_baselines.py tests`), G3 (v1_9 identity, 14 files), the v1_18 3-hour switch-off identity (26 files), G0.
- No G4 unless the split profile is made in the same batch.
- **OFF everywhere:** OKX trades only when a config lists it as a hedge venue. v1_18 is unchanged.

## 8. Keys (environment variables only; never in chat, never logged)
- The code will read exactly: **`OKX_DEMO_API_KEY`**, **`OKX_DEMO_API_SECRET`**, **`OKX_DEMO_PASSPHRASE`**.
  - These are the old stack's names, and the same pattern as `BYBIT_TESTNET_KEY` / `BINANCE_FUT_TESTNET_KEY`.
  - On the VM they would sit in `~/.cmft_testnet.env` beside the others.
- The owner creates them in OKX: Trade → Demo Trading → Personal Center → Demo Trading API. The docs say demo keys do not expire.
- A missing variable refuses the start before any request, and the message holds the names only.

## Verified from the OKX v5 docs (read 27 Nov at `my.okx.com/docs-v5/en/`, the EEA copy; the page cut off after about 417k characters)
- **Header:** demo requests need `x-simulated-trading: 1`.
- **Demo websocket hosts (EEA):** `wss://wseeapap.okx.com/ws/v5/public|private|business`.
- **REST signing:** ISO-8601 milliseconds timestamp; requests more than 30 s off are refused (50102).
- **Websocket login:** epoch seconds, `GET/users/self/verify`, 60009 on failure.
- **Place order for SWAP:**
  - `sz` in contracts;
  - `ordType` ioc / post_only / limit;
  - `posSide` required in long/short mode (else 51000);
  - `clOrdId` up to 32 alphanumeric characters, unique among live orders;
  - `reduceOnly` applies in net mode.
- **Account settings:** set-position-mode `long_short_mode | net_mode`; set-leverage `lever, mgnMode, instId`.
- **Rate limits:** place, cancel, amend and order details each 60 per 2 s per (user, instrument); trading limits are shared by REST and websocket; 50011 on breach.
- **Fees:** `GET /api/v5/account/trade-fee` (SWAP by instFamily; read the instrument's fee group).
- **Instruments:** ctVal, ctValCcy, lotSz and minSz (contracts), tickSz, ctType, settleCcy.

## NOT verified (each is checked by the first demo session, which needs the owner's typed yes)
- That demo trading lists **SOL-USDT-SWAP**: the docs give no demo instrument list.
  - The cheapest check is one keyless public call: `GET /api/v5/public/instruments?instType=SWAP&instId=SOL-USDT-SWAP` with the demo header. It also returns the real ctVal, lotSz, minSz and tickSz.
  - It is still venue contact, so it waits for the owner's yes.
- The demo REST and websocket hosts of the **owner's region** (the global copy did not load), and whether a `brokerId` parameter is needed.
- The `orders` channel's real fields in demo, any sequence field, and whether a cumulative fee exists.
- The response field of `/api/v5/public/time`. The probe code reads `data[0].ts`, from the K1 live check on mainnet public.
- Every error code beyond 50011, 50102, 51000 and 60009: margin, not found, duplicate id, below minimum, price limit.
- Demo rate limits (assumed equal to production); demo leverage limits; demo funding settlement.

## Owner decisions
1. **Region:** which OKX region the demo account is in (global `www.okx.com`, EEA `eea.okx.com` or US `us.okx.com`). The keys work only against that region's hosts.
2. **Margin mode** on OKX demo: cross (proposed, to match the others' setting) or isolated.
3. **OKX hedge-only** for K3 (proposed), or also a resting venue later.
4. **Config shape:** the hedge-venue list in the session config (proposed) instead of widening `venues` to three.
5. **`close_reservation` for a split profile from v1_18** (refused with split today).
6. **Go-ahead to build** this plan: about 700 to 1,000 lines across the files above, OFF everywhere, one gate set.
7. **Who closes the OKX position** (section 6, item 6).
8. **The REST host rule:** accept the two-part rule (allow-list plus a header that cannot be left out) in place of "mainnet refused before any connection".
9. **The keyless demo instruments call** (one public GET with the demo header), to confirm SOL-USDT-SWAP and its sizes before the build.
