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

## The run (Tokyo, 7 Dec 2026, 18:10 to 18:27 UTC)

Setup:
- Folder: `~/cmft_step10_20261207T181011`.
- Code: a git archive of the committed heads, outer 4bebdf0 / core 0f7c5ab (sha256 checked), since pushed.
- Wrapper: `step10_tokyo/run_step10.sh`.
- Profile: the PINNED `perp_perp_maker_taker_v1_20`, plus per run `sor.stp={}` and `oms.order_purpose=true` (STP), or the drills' own testnet-only overrides.
- Keys: read from the VM's mode-600 key files into the drill's own environment only.
- Host: Tokyo, busy (the replay queues), so no timing is reported.
- Reports, aggregates only (scanned: no order ids, no host names): `step10_tokyo/run_20261207/`.
- Every venue ended flat with no open order after every drill (cleanup and end rows).

### Conformance table (venue vs simulator)

| Case | Bybit testnet | Binance USD-M testnet | OKX demo | Simulator / platform rule | Match |
|---|---|---|---|---|---|
| Three-venue start from v1_20 + `sor.stp` | started; origin `profile:perp_perp_maker_taker_v1_20` | started | started | the send check unchanged; the STP field on every transport | yes |
| Self-trade prevention, our post-only bid resting alone, our IOC at it | PREVENTED (first attempt, two-tick spread): the IOC is cancelled with `rejectReason EC_BySelfMatch`, `cancelType CancelBySmp`; our bid still rests; read as `self_trade_expired` (1 event) | PREVENTED on attempt 4 (attempts 1 to 3: our bid was gone before the IOC, so NOT RUN, correctly no longer called a self trade): the IOC `EXPIRED` with `selfTradePreventionMode EXPIRE_TAKER` | NOT EXERCISED: two attempts at a one-tick spread, then UNCLEAR (our IOC was cancelled as an unfilled IOC, `cancelSource 14`; our bid was then filled by another participant, position +0.01, flattened) | `sor.stp` sets the field by purpose; the state machine has `STP_EXPIRE` | Bybit yes; Binance PARTLY (see mismatch 2); OKX UNVERIFIED |
| Purpose on every order (`oms.order_purpose`) | NOT DISTINGUISHED: both drill orders came back `smpType CancelTaker`, so this case does not show which purpose each carried | the two orders carried DIFFERENT modes (maker `EXPIRE_MAKER`, IOC `EXPIRE_TAKER`): a per-order field reached the transport | NOT DISTINGUISHED: `stpMode cancel_taker` on both | Step 1c: every order carries a purpose; `sor.stp` maps purpose to mode | Binance yes; Bybit and OKX not shown by this case |
| Bybit self-match and ADL names of 22e6d9b | `EC_BySelfMatch` and `CancelBySmp` seen on the venue: CONFIRMED. The ADL / takeover `createType` names cannot be triggered on testnet: UNCONFIRMED | | | `BYBIT_SMP_REASONS`, `BYBIT_SMP_CANCEL_TYPE` | yes (self-match) |
| A. Amend moves the same order | PASS | PASS | (not in this drill) | amend in place | yes |
| B. Amend to a crossing price (post-only) | PASS: amend rejected, order cancelled, `EC_PostOnlyWillTakeLiquidity`; event path equal to the simulator's | PASS: order cancelled, `CANCELED`/`GTX`, but the venue gives NO post-only reason | 7 Dec finding: OKX demo ACCEPTED a crossing amend (`maker.postonly_amend_cross_by_venue`) | AMEND_REJECTED then CANCELLED | Bybit yes; Binance end state yes, reason not given (mismatch 3) |
| B2. Amend refused, order unchanged | PASS (`110094` minimum value) | PASS (`-5029` minimum notional) | | order unchanged | yes |
| T1. Rest and cancel | PASS | PASS | | | yes |
| IOC unfilled (P5B `ioc_retry`: first hedge IOC 2 ticks passive) | BYBIT->BINANCE: PASS (retry sent, hedged on the venue, no unwind, no ghost) | BINANCE->OKX: PASS | OKX->BYBIT: NOT RUN (no real maker fill on OKX within 60 s) | the code table permits a retry | yes |
| Post-only reject / price-band reject of a hedge (P5B `hedge_ioc_retry`) | BYBIT->BINANCE: NOT RUN (no maker fill in 60 s) | | BINANCE->OKX: the forced out-of-band hedge was rejected by OKX `51006`, classified `price_band_reject`, retry NOT permitted, so the maker leg was unwound on Binance (reduce-only, filled), residual 0, no ghost. Drill verdict FAIL because it expects a hedge on the same venue (mismatch 4) | `price_band_reject`: no retry | see mismatch 4 |
| Restart and reconcile (P5B) | PASS on all three pairs | PASS | PASS | restart reconciliation | yes |
| Place, cancel, rate limit, kill switch (P5B basic) | PASS | PASS | PASS | | yes |
| Cancel on disconnect (P5B basic) | BLOCKED: `3500716 DCP of this UID is inactive` | PASS (cancelled after 10.9 s) | PASS (cancelled after 10.9 s; the docs not yet read) | | Bybit not testable (mismatch 5) |
| Three-venue quote and cancel (V3) | PASS on BYBIT->BINANCE and BYBIT->OKX | PASS on BINANCE->OKX | | | yes |
| Three-venue hedge (V3) | NOT RUN on both Bybit-maker pairs (no real maker fill in 60 s) | PASS on BINANCE->OKX | | | yes where run |
| One small parent per venue | NOT RUN | NOT RUN | NOT RUN | | see mismatch 1 |

### Mismatches and open items (each named)

1. **One small parent per venue: NOT RUN, no path.**
   - A parent is opened only from `sor.parent`. That block is allowed in TEST profiles only, and a TEST profile may not send orders (the rule stays).
   - The drill has no parent path.
   - Open item: a parent drill on v1_20 plus an `sor.parent` override would need the owner's word on letting that override onto the candidate.
2. **Binance: an STP expiry is not told apart from an IOC that expired unfilled.**
   - The REST order reply says only `EXPIRED`, and the platform counted 0 `self_trade_expired` events.
   - The order result is right (no trade, flat). The label is generic.
   - Open item: read the user-stream status (the venue may report a match-specific expiry there) before calling it STP.
3. **Binance: a post-only amend to a crossing price cancels the order without a reason.** The end state equals the simulator's; the event path cannot be asserted. No fix needed in the simulator.
4. **OKX 51006 (price limit) on a hedge is not retried.**
   - The code table classifies it `price_band_reject`, no retry, so the plan unwinds the maker leg. That is safe (residual 0, no ghost), but the hedge was not completed on the venue.
   - Open item, a design choice for the owner: retry a hedge at a price clipped into the venue's published band, or keep the unwind.
5. **Bybit cancel on disconnect cannot be tested.** The testnet account has DCP inactive. Open item (owner, account setting): enable DCP on the Bybit testnet account, then rerun the P5B basic case.
6. **OKX self-trade prevention: still UNVERIFIED.** Our bid was filled by another participant before the case resolved. Rerun with more attempts when the OKX demo book is wider.

Not reported: timings (busy host).

GATE: the conformance table is updated, and every mismatch has either a fix (the label bug, committed) or a named open item (1 to 6). **MET as written**, with three cases NOT RUN for want of a real maker fill on testnet.

## Added in this order

- New files: none in the code. Run outputs and wrappers only, in `out/`: `step10_tokyo/run_step10.sh` and `step10_tokyo/run_20261207/`.
- New classes: none.
- New functions: `scripts/testnet_amend_drill.py`, `stp_case_result`, the STP label rule (pure, unit-tested).
- New command-line options of the drill: `--stp-attempts`, `--stp-wait-s` and `--stp-set`.
