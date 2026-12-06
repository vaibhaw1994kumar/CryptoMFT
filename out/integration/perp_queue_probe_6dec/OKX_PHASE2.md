# Perp queue probe, phase 2 (OKX swap): plan, 6 Dec 2026

Owner, 6 Dec: OKX **"Phase 2 after Bybit/Binance"**: launch the Bybit and Binance probe first; then add OKX by reusing the core OKX code, an OKX demo hour, then OKX mainnet cells; the gates are the same (`PERP_PROBE_GATES.md`), written before any OKX order. Nothing here is built or sent today.

## Reuse note

- EXISTS (core, `crypto_MFT_arb_platform/src/crypto_stat_arb/`):
  - `testnet.py` `OkxV5SwapDemoTransport`: OKX v5 SWAP on the DEMO environment as a full venue: post-only, GTC, IOC, reduce-only, amend in place, cancel, query, fee rate, account check; contracts ↔ base (`adapters.okx_base_to_contracts`, `okx_contracts_to_base`); a request without `x-simulated-trading: 1` is refused before any connection.
  - `private_stream.py` `OkxPrivateStream`; `adapters.normalize_okx_books` (public books); `derivatives.py` `OkxDerivativeMerger`; the OKX recorder used on the VM (`out/integration/okx_recording_2dec/`).
  - Demo facts already proven (Tokyo VM, 2 Dec, `out/integration/okx_drill_2dec/DRILL_VM_RERUN_RESULTS.md`): account check, IOC open and close, rest / amend / cancel, and a crossing post-only is **accepted then cancelled by the venue** (`cancelSource=31`), not refused on the place request. The probe's Q3 (PostOnly) must count that case as a reject.
- EXISTS (probe, `order_lifecycle_logger/ollog/`): `fillprobe.py` (perp_v2 plan, paper mode, mainnet guard), `mainnet.py` (`MAINNET_MARKETS`, `LIMITS_V2`), `venues.py` (its own Bybit and Binance clients), `capture.py`, `replay.py`, `calibrate.py`. `PERP_MARKETS = ("bybit_linear", "binance_futures")`: no OKX.
- CHANGE (proposed, each needs the owner's yes when it comes up):
  1. ollog gets an `okx_swap` market whose orders go through the core's `OkxV5SwapDemoTransport` (no second OKX signer or order client in ollog), and whose capture uses the core's book normaliser.
  2. Mainnet OKX: the core transport is DEMO-only by design (host allow-list plus the demo header). A mainnet OKX order path is a change to that safety rule in the core and needs its own owner yes, keys and the typed confirmation, as `mainnet.py` does for Bybit and Binance.
  3. `ollog/replay.py` maps `okx_swap` to the backtester's OKX venue; the capture must load through `new_backtest`'s event loader (to check: the OKX capture layout against the loader).
- NEW: none decided. If the OKX market cannot fit inside `ollog/venues.py` and `fillprobe.py`, I stop and ask before any new file.

## Steps

1. Phase 1 runs cleanly for at least 2 UTC days (D1–D3 pass).
2. Build the `okx_swap` market in ollog (reuse above), tests offline, then a paper hour on the live OKX public feed (nothing sent).
3. OKX DEMO hour with the perp_v2 plan (demo keys, `x-simulated-trading: 1`): plumbing only, like the Bybit and Binance testnet hour of 15 Nov. Demo queues are not mainnet queues.
4. The owner's yes for the mainnet OKX path (CHANGE 2), the sub-account keys (trade only, no withdrawal) and the limits (suggested: the same `LIMITS_V2` numbers, OKX symbols added to the allow-list).
5. OKX mainnet cells, launched by the owner as in `LAUNCH_STEPS.md`; FIT and CHECK days by the gates file's rule, scored with Q1–Q4.

## Open facts to check at phase 2 start

- Whether MNT-USDT-SWAP is listed on OKX (left out and recorded if not); `ctVal`, `lotSz`, `minSz`, `tickSz` of each instrument from the venue's instruments (one public GET, needs a yes, OPEN_ITEMS item 14).
- The minimum order in USDT at the probe's price (the 25 USDT per order ceiling must allow one lot).
- `51603` as "order does not exist" (UNVERIFIED code in the core transport).

## Added in this order

- Files: this plan. Source files, classes and functions: none.
