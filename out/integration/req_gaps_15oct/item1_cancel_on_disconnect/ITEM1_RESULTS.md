# 15 Oct item 1: cancel on disconnect, three venues (built 3 Dec 2026; OFF in every profile)

Owner 3 Dec: "Yes, build it that way" (Bybit coded but OFF until the account has it). No keys, no testnet, no order sent: venue answers in the tests are SYNTHETIC, in the shapes the public docs give.

## Venue facts (public API docs, read 3 Dec through a fetch agent)
| Venue | Mechanism | Built | Status |
|---|---|---|---|
| Binance USD-M | `POST /fapi/v1/countdownCancelAll` {symbol, countdownTime ms}; per symbol; each call replaces the countdown; 0 stops it; docs example: call every 30 s with 120 s | `BinanceFuturesTestnetTransport.cancel_all_after` | docs read; works once the profile switches it on |
| Bybit | `POST /v5/order/disconnected-cancel-all` {timeWindow 3-300 s, product DERIVATIVES}; account level; "only available for Ins clients" (institutional; VIP excluded), enabled through the client manager; triggers on a PRIVATE WEBSOCKET disconnect with the `dcp` topic subscribed | `BybitV5LinearTestnetTransport.cancel_all_after` | refused at start unless the profile declares `bybit_account_dcp: true`; the `dcp` topic is NOT subscribed by this build: UNVERIFIED until a drill on an eligible account |
| OKX | `POST /api/v5/trade/cancel-all-after` {timeOut seconds as text; 0 stops it}; range 10-120 s ASSUMED | `OkxV5SwapDemoTransport.cancel_all_after` | UNVERIFIED: the docs page could not be read and the Mac cannot reach OKX; a demo drill from the VM (needs the owner's yes) confirms path, range and response |

## What was built (extends existing modules; no new source file)
- `config.cancel_on_disconnect_from_profile`: the profile block `oms.cancel_on_disconnect` {window_s, refresh_s, venues, bybit_account_dcp}; absent in every profile (OFF). Refuses: unknown keys, a refresh longer than window/3 (at least three re-arms per window, ASSUMED margin), a venue with no mechanism, a window outside the venue's range, Bybit without the declaration.
- `testnet.py`: transport action `CANCEL_ALL_AFTER` and one `cancel_all_after` per perpetual transport (above); any refusal raises.
- `sdk.TestnetVenueAdapter.arm_cancel_on_disconnect(instrument_id, window_s)`.
- `paper_live.LivePaperSession`: `cancel_on_disconnect` (None = OFF). Before the first order every listed venue is armed (a refusal stops the start and gives the owner lease back); the ticker re-arms every refresh_s off the event loop; a failed re-arm is recorded; when a venue's last good arm is window_s old the venue has cancelled our orders on its own, so the kill switch trips once (keep_risk_reducing, source CANCEL_ON_DISCONNECT). A simulated session (no venue adapters) records NOT_APPLICABLE and sends nothing. No disarm at shutdown (the countdown then cancels anything left).
- `session_replay.live_paper_setup` carries the block; `cli.py live-paper` passes it; switch row `oms.cancel_on_disconnect` in `profiles.py`. A replay never reads it.

## Tests and gates
- Tests written first (`tests/test_restart_resilience.py::CancelOnDisconnectTests`, 7): all failed before the build (`tests_before_build.log`), all pass after.
- Touched test files (resilience, session limits, OKX K3, fee check, perpetual path, forward testnet, profiles, CLI / paper users): **362 passed** (`touched_tests.log`).
- v1_18 3-hour identity and G0: `gates/gates.out`.
- Not run: full G1, G3 (owner rule of 1 Dec); no venue drill (keys / testnet need the owner's yes).

## Open (owner)
- Bybit: does the account have DCP (institutional)? If yes: subscribe the `dcp` private-websocket topic (the private streams module) and drill it.
- OKX: a demo drill from the Tokyo VM to confirm the endpoint (needs a yes; after the recording ends, 19:32 UTC).
- Which profile version turns it on (the v1_19 candidate, item 6).
