# Code-only gaps of the 7 Dec review: read-only checks and the venue conformance table (user 7 Dec: "Code-only gaps")

Source of the gap list: `ems_sor_review_6dec/REVIEW_SECTIONS_1_15_7DEC.md` (86 requirements) and `ems_sor_review_6dec/STATUS_AGAINST_DOCS_6DEC.md`.
Read at core 879bb95 / outer 840b98e. No code, profile or test changed for this file. Nothing was sent to any venue.

## Reuse note (written before this file)

- **EXISTS:**
  - `phase1/drill_v115/PER_VENUE_OUTCOMES.md` (20 Nov): per-venue outcomes of the amend drill, Bybit and Binance testnet. It is the seed of the conformance table below; its rows are carried over, not redone.
  - `client_proof/proof_5b/PROOF_5B_RESULTS.md` (4 Dec): ten forced cases on three venues.
  - `okx_drill_2dec/DRILL_VM_RESULTS.md` and `DRILL_VM_RERUN_RESULTS.md` (2 Dec): OKX demo S1–S5.
  - `private_stream_23nov/PRIVATE_STREAMS_RESULTS.md` and the 24–25 Nov testnet STREAM step.
  - `phase1/PHASE1_RESULTS.md` F07 recorded fixtures; `sor_desk_5dec/SOR_DESK_RESULTS.md` (self-trade fields).
  - In code, the venue rules the platform acts on live in `venue_semantics_perp.py` and `capabilities.py` (core). This file is the evidence table beside them, not a second copy of the rules.
- **CHANGE:** none.
- **NEW:** this results file (no source file, no class, no function).

## What "code-only" leaves out, and why

These gaps from section 4 of the 7 Dec answer are not code-only and are not worked on here:

| Gap | Why it is not code-only |
|---|---|
| Own liquidity subtracted before sizing | The rule (OWN-1) is built; turning it on in v1_20 is a profile change that needs the owner's yes |
| Seven route-cost terms without a model | The owner chooses a model per term |
| Reduce-only minimum-notional exemption per venue | Needs real orders (testnet or mainnet) |
| Emergency price source for unwinds; stale-valuation policy | Open owner design questions |
| Capacity statement | Needs more accepted recorded days |
| Pair-close fallback (F05 time stop and other triggers) | Another session runs the time-stop before and after on v1_20 right now (`time_stop_close_7dec/`, started 02:19); the triggers are built, so what is left is a profile choice |
| Cost-chain split of partly hedged pairs; markout cuts by volatility | Code-only, but they live in core `metrics.py`, which another session is editing (execution benchmarks, uncommitted). Held until that batch is committed: one session edits the code at a time |

## A. The review's unchecked rows, settled by reading the code

| Review row (section) | Was | Now | Evidence |
|---|---|---|---|
| The hedge clock starts at the maker execution, including the notification delay (8) | NOT CHECKED | **NOT MET** | The residual clock `plan.residual_since_ts_ns` is set by `_recompute_plan_economics` from the timestamp it is given (`oms.py:1294-1296`). A maker fill reaches the OMS as an order update and is applied at `update.observed_ts_ns`: `_price_fills`, `apply_fill`, `_fill_triggered_react` (`oms.py:3236-3263`). The venue's own time is carried as `event_ts_ns` (`oms.py:2704-2712` for a venue status, `private_stream.py:381-391` for a stream message) but does not start the clock. So the clock starts at local receipt; the notification delay is outside the residual age. The delay is measured elsewhere, in the cost chain's notification and processing term. |
| Hedge-cap rounding never loosens the cap (8) | not checked | **MET** | One helper rounds every IOC, hedge and unwind limit: `limit_on_grid` (`ems/layer.py:126-128`), a buy rounds down, a sell rounds up. Both cap rules call it (`hedge_cap_on_grid`, `hedge_cap_size_aware`), and an off-grid planned price is moved with it before sending (`oms.py:5397-5399`). Tested in `tests/test_residual_exposure.py` and `tests/test_session_replay.py`. |
| Dust stays in delta, P&L, margin and the unhedged-risk budget (11) | PARTLY (margin and breaker not traced) | **MET, with one stated exemption** | Dust is a ledger position on its venue, so P&L and the margin check (which read `ledger.positions`) carry it. The breaker counts and reports it (`dust_base`, `max_dust_residual_base`) but a net below one lot never starts the net-exposure timer (`circuit_breaker.py:249-260`; owner rule of 13 Nov). The aggregate cap (50 USDT per direction, ASSUMED) stops new risk. |
| The 8.15 against 3.83 bps figures use the same weights, notional, fees and horizon (3) | NOT CHECKED | **Superseded, not rechecked** | The figures come from the 24-fill S0 sample of 29 Oct. `cost/shortfall/SUPERSEDED.md` (14 Nov) replaces that result with the probe shortfall (7-day TRAIN, 2,035 fills; SELECT, 692 fills); `framework_reissue_6dec/REISSUE_NOTES.md` lists them as superseded. No file redoes the like-for-like comparison, so it cannot be settled without a rerun. |

**Feed burst on Tokyo (status item 6):** no result. The idle-host job (`~/cmft_burst_20261206T072428`, `run_burst_when_idle.sh`) is still waiting at 21:08 UTC (Tokyo clock): the host stays at load about 2.0 with two other sessions' v1_20 replays running. It gives up at 07:24 UTC and writes NOT_IDLE.

## B. Venue and product conformance table (review section 9: "a venue and product conformance matrix, OKX included")

Products: Bybit USDT linear perp, Binance USD-M perp, OKX USDT swap; SOL only. Environments: **T** = testnet (Bybit, Binance), **D** = OKX demo. **No cell is tested on mainnet.** Aggregates only.

| Behaviour | Bybit | Binance | OKX | Source |
|---|---|---|---|---|
| Place a post-only limit; cancel | PASS (T) | PASS (T) | PASS (D) | proof 5b cases 1-2; OKX S3 |
| Post-only that would cross on entry | ended by the venue (T, amend drill) | ended by the venue (T) | accepted, then cancelled by the venue, `cancelSource=31` (D) | drill_v115; OKX S4 |
| Amend moves the same order | PASS (T) | PASS (T) | PASS (D, S3) | drill_v115; OKX S3 |
| Post-only amend to a crossing price | order ENDED, reason `EC_PostOnlyWillTakeLiquidity`; simulator equal in end state and event path (T) | order ENDED, no post-only reason given; end state equal, event path reason UNKNOWN (T) | amend ACCEPTED and the order stayed live (D, S5 RECORDED). Whether it actually crossed at that instant is not shown. **Differs from both other venues and from the simulator's `cancel_order` rule** | drill_v115; OKX S5 |
| Amend the venue refuses | AMEND_REJECTED, order kept (T) | AMEND_REJECTED (`-5029` min notional), order kept (T) | not tested | drill_v115 |
| Amend after a fill | refused by the OMS before sending (T); the venue's answer not exercised | same (T) | not tested | drill_v115 |
| Amend timeout, disconnect during an amend, duplicate Filled, fill during a pending amend | not inducible on testnet; fake venues only | same | same | `tests/test_perpetual_path.py` |
| Reduce-only at the minimum quantity | ACCEPTED (T) | ACCEPTED (T) | not tested | drill_v115 |
| Reduce-only below the minimum notional | **UNTESTED** | ACCEPTED once (T): exempt on testnet | **UNTESTED** | drill_v115 |
| IOC hedge after a real maker fill | PASS (T) | PASS (T) | PASS (D) | proof 5b case 6 |
| IOC rejected by the venue, classified, no retry where not permitted, then unwind | PASS, `110094` min order value (T) | PASS, `-4024` price band (T) | PASS on rerun 2 (D); `51006` added to the classifier table | proof 5b case 7 |
| IOC retry after an unfilled IOC | PASS (T) | PASS (T) | PASS (D) | proof 5b case 7b |
| Residual unwind with the hedge held | PASS (T) | PASS (T) | PASS (D) | proof 5b case 8 |
| Kill switch; own rate-limit buckets | PASS (T) | PASS (T) | PASS (D) | proof 5b cases 3-4 |
| Cancel on disconnect | **BLOCKED**: `3500716` DCP inactive (institutional accounts only; owner: excluded) | PASS, cancelled after 10.9 s (T) | PASS, cancelled after 11.3 s (D) | proof 5b case 5 |
| Restart: plan reloaded, quote adopted, no second order | PASS (T) | PASS (T) | PASS (D) | proof 5b case 9 |
| Reconcile against the venue's orders, executions and positions | PASS (T) | PASS (T) | PASS (D) | proof 5b case 10 |
| Private order stream | PASS (T, STREAM step 24-25 Nov; fill to hedge 10.6-11.8 ms) | PASS (T, same) | login and first message after a place (D; 5 orders, median 39.0 ms) | private streams memo; OKX rerun |
| Account rules read (tier, leverage, margin mode) | risk id and tier read (T; riskId 281, leverage 10, cross) | brackets and position risk read (T; leverage 20, the profile expects 10) | leverage read only, 3x cross, net mode (D); account-tier reader built, OFF | F07 fixtures; OKX rerun |
| Venue-reported fee on a fill | stream fee replaces the modelled fee (built 24 Nov); `cumFeeDetail` reader built 7 Dec, tests only | stream fee (built 24 Nov) | not checked | core 77cb7ee, c6193be |
| Self-trade prevention field | built (`smpType`); expiry names from the docs, **UNCONFIRMED** on a live response | built (`selfTradePreventionMode`; `EXPIRED_IN_MATCH`) | built (`stpMode`; `cancelSource 32`) | SOR_DESK_RESULTS; **testnet order NOT RUN** (owner) |
| Production fee tier and account tier | **never read** | **never read** | **never read** | needs production read-only keys |

**Status of the review row:** PARTLY, no longer NOT MET. The table exists, OKX included, but every cell is testnet or demo. Four behaviours are untested on at least one venue: reduce-only below the minimum notional, the amend refused, amend after a fill on OKX, and live self-trade expiry. OKX's crossing amend differs from the simulator's rule.

**One finding for the owner:** on the OKX demo a post-only amend to a crossing price was accepted and the order rested. The simulator ends such an amend (`maker.postonly_amend_cross: cancel_order`, set from the Bybit and Binance testnets). If OKX is ever a maker venue with amends on, this rule is wrong for OKX. Whether the price actually crossed at that instant was not shown, so this needs one more demo amend before any change.

## Added in this order

- New files: this results file. No source file.
- New classes: none.
- New functions: none.
