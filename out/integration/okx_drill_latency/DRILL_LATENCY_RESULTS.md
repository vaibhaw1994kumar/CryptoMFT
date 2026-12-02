# OKX demo drill: leverage read and order-entry latency added (2 Dec)

- **Owner:** "Yes, add and rerun" (coordinator chat, 2 Dec), to add the leverage and the VM order-entry latency to the OKX drill and rerun it.
- **Changed:** `scripts/testnet_amend_drill.py` `step_okx` only (extended; no new file).
  - **Leverage (S1):** READ with `GET /api/v5/account/leverage-info` for SOL-USDT-SWAP and the transport's margin mode (`td_mode`, cross). The report keeps `mgn_mode`, `lever` and `pos_side` only. A read error is recorded in S1 and does not stop the drill. **The drill never sets leverage:** no `set-leverage` path in the script, and no POST to `/api/v5/account/*` (tested).
  - **Latency:** each REST call is timed around the HTTP call, from request send to the HTTP response (signing excluded, connection setup included), by type: place, amend, cancel, query. The private stream's first message for each placed order is timed from just before its place request. Reported as count, min, median and max in ms; aggregates only; labelled **SMALL SAMPLE** (at most 8 demo orders). Host clock: `time.perf_counter_ns`.
- **Tests, written first** (`tests/test_okx_demo_k3.py::OkxDrillLeverageAndLatency`, 3, on the fake demo exchange):
  - the leverage is read by instrument and margin mode and never set;
  - each call type is timed with a fake clock (exactly 1 ms each), aggregates only, and the place count equals the budget's;
  - the ms summary, and the stream sink keeps only each order's first message.
  - **Before the build** (the old script, `tests_before_build.log`): 3/3 failed, for the right reasons (no `clock_ns`, no `_ms_summary`, no `leverage`). This is also the revert check. My first before-build run was invalid (a helper named `run` clashed with unittest) and was redone.
  - After: the OKX test file, 39 passed.
- **Related test files** (21: testnet, the drill, OKX, private stream): **624 passed, 0 failed** (`related_tests.log`).
- **Gates** (frozen copy `treeDrill`): v1_18 3-hour identity **26/26**, G0 **PASS 31/31** (`gates/`). G1 and G3 deferred (owner).
- **Next:** the coordinator syncs the VM to the committed HEAD; then the drill is rerun from `~/cmft` (at most 8 demo orders, keys loaded only inside the command).
- **Backup:** `crypto_MFT_arb_platform/_backups/okx_drill_latency_20261202_215213/`.
