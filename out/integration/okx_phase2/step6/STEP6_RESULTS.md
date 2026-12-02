# OKX phase 2, step 6: OKX start-up wiring (2 Dec)

- **Owner:** the Phase 2 build order (`out/integration/okx_phase2_plan/PHASE2_PLAN_CHECK.md` section 3, step 6: C13, C16, C10): new wiring, used only when OKX is configured. OKX is still refused by the testnet factory and at session start until step 8. Gates: targeted tests, the v1_18 3-hour identity and G0; G1 and G3 deferred (owner).

## What was built (core `testnet.py`, `paper_live.py`)
| Item | Today | Change |
|---|---|---|
| **C13** private-stream router | Built with no `okx_contract_values`: every OKX order message would be dropped silently (`okx_instrument_without_contract_value`). | `okx_contract_values_of(adapters)`: instId -> ctVal from the OKX adapter's own instrument rules (the OKX transport refuses to be built without them). `private_stream_router_options`: no OKX stream = no extra argument (today's call); an OKX stream with no values = **refused at start**. The paper session uses it. |
| **C16** margin mode | `margin_modes={"BYBIT": MODE}`: OKX's tdMode never set from the run. | `testnet_adapter_options(...)`: without OKX, exactly today's `margin_modes` (and nothing read); with OKX, `{"BYBIT": MODE, "OKX": MODE}`. Binance is not given a margin mode: its transport does not read one. |
| **C13** OKX instrument rules for the factory | Not passed (an OKX adapter could not be built). | With OKX: ctVal, lotSz, minSz and tickSz **read** from the OKX demo public instruments (one request per instrument, demo host and header only); refused when not listed. Never guessed. |
| **C10** fee and tier readers | not checked | **Checked:** OKX has a fee reader (`account_fee_rate`). **It has no account tier reader** (`account_risk_tiers` is the base class's refusal). So a start-up tier check with OKX fails closed (refuses to start), which is safe. **Not built:** OKX's position tiers are sized in contracts, not notional, so a reader needs a conversion rule and an observed demo response. That is an owner decision (see "Open"). |

## Tests, written first (`tests/test_okx_demo_k3.py::Phase2Step6OkxStartUpWiring`, 3)
- The router reads OKX contract values from the adapter; no OKX stream gives no extra argument; an OKX stream without values is refused.
- The factory options: two venues give exactly today's `margin_modes` and read nothing; with OKX, OKX's margin mode and the rules read from a fake demo instruments answer (demo host, demo header, the query); an unlisted instrument is refused.
- C10 as a fact: OKX has a fee reader and no tier reader (this test passes before and after; it records the state).
- **Before the build:** 2 failed, 1 passed (the C10 fact) (`tests_before_build.log`). **After:** the OKX test file, 42 passed. **Revert check:** the same 2 fail with the old files (`revert_check.log`).

## Related tests and gates (frozen copy `treeP2S6`)
- **Related test files** (48: testnet, paper, private stream, OKX, the session): **1,353 passed, 0 failed** (`related_tests.log`).
- **v1_18 3-hour identity: 26/26 equal; G0: PASS 31/31** (`gates/`). G1 and G3 deferred (owner).

## Open (owner)
- **The OKX account tier reader** (C10): whether to build one, and how. OKX position tiers are in contracts; the core's `TierSchedule` is in notional (USDT). Until then a session with OKX and the account tier check refuses to start.
- Step 8 (lift the three-venue refusals) needs the owner's yes.
- **Backup:** `crypto_MFT_arb_platform/_backups/okx_p2_step6_20261202_231830/`.
