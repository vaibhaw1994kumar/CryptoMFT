# OKX demo drill on the Tokyo VM, 2 Dec: S1-S4 PASS, S5 RECORDED

- **Owner:** "run the OKX demo drill S1-S5 ..." and then "Tokyo VM" (build chat); "Yes, run the drill" (coordinator chat). The coordinator copied the key file to the VM on the owner's "You copy it" (mode 600, sha256 equal to the Mac copy; I did not open it).
- **Where:** Tokyo VM, `~/cmft/crypto_MFT_arb_platform` at outer `a7b4b01` / core `699b9e5` (VM_SYNC_HEADS.txt); no newer code synced.
- **Command:** `scripts/testnet_amend_drill.py ~/cmft/out/okx_drill_2dec --steps OKX`, `PYTHONPATH=src`, `~/cmft/venv/bin/python`. The key file was sourced only inside that command's subshell; nothing was printed, exported to a login shell or written to a file.
- **Copied back:** `okx_demo_drill_vm.json` (the drill's own report: states and counts, no order ids, no raw responses; checked: no long ids) and `drill_stdout_vm.log` (the 7-line step summary).
- **Demo orders placed:** 5 of the budget of 8; 0 refused. Cleanup: 1 cancelled, 0 errors, 0 drill orders open, position 0.

| Step | Result | What was observed |
|---|---|---|
| S1 account | **PASS** (was FAIL on 29 Nov: the account was in Spot mode) | market linear, position mode ONE_WAY (net), margin mode CROSS; fee maker 0.0002, taker 0.0005 (signs negated from OKX's, UNVERIFIED on demo); position 0 before |
| S2 IOC open + close | PASS | each ACKNOWLEDGED then FILLED 0.01 SOL, TAKER on the private stream; position 0.01 then 0 |
| S3 rest, amend, cancel (REST) | PASS | place live; amend -> REPLACED then live; cancel -> canceled, 0 filled; the queries agree at each stage |
| S4 post-only that would cross | PASS | **accepted, then cancelled by the venue at the submit, no fill: `state=canceled`, `cancelSource=31`, `cancelSourceReason` "This post-only order will take liquidity from maker orders."** So OKX does NOT reject a crossing post-only at order entry: the ack comes first, then a cancel with cancelSource 31. The plan's UNVERIFIED row is now observed (demo). |
| S5 amend to a crossing price | RECORDED | the amend was ACCEPTED and the order stayed `live` (stream and query), not cancelled; the cleanup cancelled it (cancelSource 1). Not a pass/fail step. |
| Private stream | enabled, 1 login, 0 disconnects | every step's states arrived (live, filled, canceled with cancel source) |
| Instrument rules (public, demo) | observed | SOL-USDT-SWAP: ctVal 1 SOL, lot 0.01, min size 0.01, tick 0.01, state live |

**Not in the report (the drill does not measure them):**
- **Order-entry latency on the VM:** not recorded by this drill. Measuring it needs either a timing field in `step_okx` (code change) or the K1 probe (25 Nov: about 9 ms p50 Tokyo, public requests).
- **Leverage:** not read by the drill's S1. Mode (one-way), margin (cross) and fees were read.
- **S5's meaning:** whether the amended price actually crossed at the venue at that instant is not shown (the report keeps states only); the order rested.

**One mistake, mine, before the drill:** I ran `testnet_amend_drill.py --help` on the VM to read its options. The script has no help option, so it started its default Bybit/Binance drill (profile v1_15, Keychain keys). It stopped at the first credential read (the VM has no macOS Keychain) inside the adapter build, before any signed request: no order and no account read. It left an empty folder `--help` in the VM code folder, which I removed (`rmdir`, empty).
