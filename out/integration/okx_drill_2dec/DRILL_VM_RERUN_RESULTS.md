# OKX demo drill rerun on the Tokyo VM, 2 Dec: S1-S4 PASS, S5 RECORDED; leverage and latency added

- **Owner:** "Yes, add and rerun" (coordinator chat); "Yes, rerun it now" (typed in the build chat, 2 Dec, after the auto-mode check refused a rerun relayed only by the coordinator).
- **Code on the VM:** outer `af6dae6` / core `616b66d` (synced by the coordinator, 812 files matched by hash). The drill change: `out/integration/okx_drill_latency/DRILL_LATENCY_RESULTS.md`.
- **Command:** `scripts/testnet_amend_drill.py ~/cmft/out/okx_drill_2dec_rerun --steps OKX` from `~/cmft/crypto_MFT_arb_platform`, `PYTHONPATH=src`, `~/cmft/venv/bin/python`; the key file sourced only inside that command's subshell; never `--help`.
- **Copied back:** `okx_demo_drill_vm_rerun.json` (no order ids or raw responses; checked: no long ids) and `drill_stdout_vm_rerun.log` (the step summary).

| Item | Result |
|---|---|
| S1 account | PASS (cross margin, one-way) |
| S2 IOC open and close | PASS |
| S3 rest, amend, cancel | PASS |
| S4 post-only that would cross | PASS: accepted, then cancelled by the venue, `cancelSource=31` (as in the first run) |
| S5 amend to a crossing price | RECORDED |
| **Leverage (read, never set)** | **3x, cross margin, position side net**, SOL-USDT-SWAP |
| Orders placed | 5 of the budget of 8; 0 refused |
| Ended flat | **yes**: position 0, 0 drill orders open, 1 cancelled by the cleanup, 0 cancel errors |
| Private stream | 1 login, 0 disconnects |

**Order-entry latency from the Tokyo VM to the OKX demo REST host. SMALL SAMPLE (5 orders), demo not production; host clock `perf_counter_ns`:**

| Call | Count | Min ms | Median ms | Max ms |
|---|---|---|---|---|
| place | 5 | 37.7 | 40.7 | 55.4 |
| amend | 2 | 35.1 | 35.8 | 36.4 |
| cancel | 2 | 33.4 | 37.2 | 41.1 |
| query (the transport's order queries) | 18 | 30.3 | 37.6 | 62.3 |
| private stream, first message after a place | 5 | 35.9 | 39.0 | 52.2 |

- **What the REST numbers include:** request send to the HTTP response, timed around the HTTP call. Signing is excluded; **connection setup is included**. **Checked in the code:** the transport's HTTP helper (`testnet.urllib_http`) calls `urlopen` once per request, with no kept-alive connection, so every timed call includes a new TCP connection and TLS handshake. The 25 Nov K1 probe (public requests) measured about 9 ms p50 from Tokyo. So these ~35-40 ms overstate what a kept-alive production connection would see; they are not the venue's own latency.
- **Stream definition:** from just before the place request to the order's first private-stream message. It can arrive before the REST response.
- **The leverage (3x)** is the demo account's own setting, read with `GET /api/v5/account/leverage-info`; the drill never sets it.
