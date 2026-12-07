# Step 10: testnet conformance and SOR drill (build instructions of 7 Dec)

Authority:
- Owner, 7 Dec 2026 (`out/integration/owner_decisions_7dec/DECISIONS.md`, row 1): "Yes, u can go for testnet ... I have provided testnet keys for Binance and Bybit, demo trading for OKx, use that".
- Owner, this session, 7 Dec: "go ahead and complete all steps", then "go with your recommendation for any question, without asking me".

Rules kept:
- Bybit testnet, Binance USD-M futures testnet and OKX demo only. No mainnet key, no mainnet order.
- The keys are read by the drill only, from the Tokyo VM's key files (`--keys env`).
- Reports hold aggregates only: no order ids, no raw responses.
- The profile is the pinned v1_20 plus per-run overrides. A TEST profile cannot send orders, and that rule stays.

## Reuse note (written before any code)

**EXISTS:** `scripts/testnet_amend_drill.py` already runs every drill this step names, on v1_20 plus overrides:
- `step_stp`: self-trade prevention with `sor.stp`, and the three-venue start;
- `step_stp_dry`: the same, with no key and no request;
- the amend steps A, B, B2, C and D;
- P5B: basic, `ioc_retry`, `hedge_ioc_retry`, `residual_unwind` and `restart_reconcile`;
- V3: the three-venue start.

Its tests are in `tests/test_perpetual_path.py`, class `StpDrillUser7Dec`.

**CHANGE:**
- `step_stp`: the result label. The 7 Dec Tokyo run called a case SELF_TRADED when our post-only bid had been rejected by the venue (-5022) and nothing filled (DECISIONS.md finding 2). Now:
  - a case where our bid was not resting before the IOC is NOT RUN;
  - SELF_TRADED needs a fill with our bid gone and the position unchanged;
  - PREVENTED needs no fill with our bid still resting;
  - anything else is UNCLEAR.
- `step_stp`: `--stp-attempts N` and `--stp-wait-s S`. Each venue waits up to S seconds for a spread of two ticks or more, and a NOT RUN case is retried up to N times. Every attempt is kept in the report. Testnet books are often one tick wide, which made both 7 Dec runs NOT RUN on Bybit and OKX.
- The command line: `--stp-set KEY=VALUE` adds per-run overrides on top of `sor.stp={}` (for example `oms.order_purpose=true`, the Step 1c purpose on every order). The dry start reads it too.

**NEW:** `stp_case_result` (a pure function in the same script), so the label rule can be unit-tested. No new file or class.

Tests: `test_step10_a_rejected_maker_is_not_run_and_self_traded_needs_a_fill` (six cases).

Gates (`gates/10/`):
- tests: 3,087 passed, 1 failed (the recorder rotation timing test under the full parallel suite; run alone, 33 passed);
- v1_18 3-hour identity: 26 of 26 equal;
- G0: PASS.

Dry start (Mac, no key, no request):
- `--profile perp_perp_maker_taker_v1_20 --steps STP --stp-override --stp-dry`: PASS.
- With `--stp-set oms.order_purpose=true`: PASS.
- `http_requests_attempted` was 0 in both.
