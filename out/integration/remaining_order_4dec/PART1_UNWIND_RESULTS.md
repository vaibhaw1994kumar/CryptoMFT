# REMAINING ORDER (4 Dec), Part 1: unwind venue order

Rules: standing rules unchanged; one commit per item; tests first; switch OFF; no profile changed.

| Item | What | Result |
|---|---|---|
| 1.1 | unwind tries the maker venue first, reduce-only; the flat hedge venue only if the maker venue cannot unwind, with an alarm; switch OFF | **built** (core a5fa925); **entry plans only** after the owner's 4 Dec 21:30 decision (closing plans keep the configured order) |
| 1.2 | F05 (b) (reversal of a closing fill) still passes | **PASS** with the switch OFF (existing test) and ON (new test) |
| 1.3 | how a late-hedge fill is recorded today | **reported below** (by the code and a fake-venue run) |
| 1.4 | testnet cases 7 and 8 with the switch ON | **PASS x6** (owner 4 Dec "Yes, use the keys"): every residual closed on the maker venue, reduce-only; no unwind to the hedge venue; no alarm; net 0 without cleanup; accounts flat |

## 1.1 What was built

Switch `residual_policy.unwind_maker_venue_first` (core `execution.py`), default False. The profile key is `oms.unwind_maker_venue_first`. It is passed into the raw config only when a profile sets it, and no profile sets it, so v1_18..v1_20 are unchanged. It is registered in `new_backtest/profiles.py` as LEGACY_COMPAT and allowed in `config_schema.py`.

With the switch ON (`oms.py`):
- **Venue order.** `_unwind_venues` puts the plan's maker venue first: the venue of its post-only PRIMARY child, which is the venue holding the position the residual came from. The configured order follows. There is no effect on a flatten plan (`inherited_base`, already closed where the position is), on a plan with no single maker venue, or on three-venue plans beyond the reorder (the "own two venues only" rule is kept).
- **"Cannot unwind"** means the maker venue has no tradable book, the residual is below its minimum, the order failed the API contract, or the venue rejected it. Only then does the unwind move on to the other venue.
- **An unfilled or part-filled maker-venue unwind** (an IOC that found nothing) is retried on the maker venue at the next evaluation. It is never sent on to the flat venue. The normal attempt limit, and then `UNWIND_EXHAUSTED_ALARM`, still apply.
- **Alarm.** When an unwind order is about to go to a venue other than the maker venue, the OMS writes `UNWIND_ON_FLAT_VENUE_ALARM` with the venue, the maker venue, why the maker venue could not unwind, and the residual. It also counts `unwind_on_flat_venue_alarms` and persists the record. All of this happens once per plan.
  - **ASSUMED:** the alarm is a record and does not hold new risk. The order does not ask for a hold, and it is not added to `unwind_exhausted_alarms`. The owner decides whether it should hold.
- **The reduce-only flag is unchanged.**
  - With `close_reservation` on (v1_18..v1_20), F05 (b) applies: an order is reduce-only only where it reduces that venue's position. So the maker-venue unwind of an entry plan is reduce-only, and the hedge-venue fallback is an ordinary order.
  - With `close_reservation` off (reference profiles), every unwind stays reduce-only, so a fallback to a flat venue is refused there. This is the reference rule, kept.
- **Side effect.** `_flatten_exhausted_at_kill` uses the first unwind venue, so with the switch ON the kill-switch flatten of an exhausted residual also goes to the maker venue. `_unwind_venues_down` (all venues untradable) is unaffected.

Tests (outer), written first. Each failed on the old core because the switch did not exist; all pass now.
- `tests/test_fill_triggered.py` `UnwindMakerVenueFirst`, 6 tests, on the T8 case (maker fills on BYBIT, BINANCE rejects the hedge with -4024, not retryable):
  - OFF: the hedge venue first, as today.
  - ON: the residual closes on BYBIT, reduce-only and FILLED. BINANCE gets no unwind (one order only, the rejected hedge). No reduce-only refusal and no alarm. Holds with and without `close_reservation`.
  - ON, no BYBIT book: falls back to BINANCE (not reduce-only), with one alarm (why `book_unavailable`), no risk hold, net 0.
  - ON, BYBIT refuses the unwind: falls back to BINANCE, with one alarm (why `rejected: ...`).
  - ON, BYBIT IOC unfilled: retried on BYBIT and filled; BINANCE gets nothing and no alarm is raised.
  - ON without `close_reservation`, no BYBIT book: the fallback stays reduce-only and is refused on every attempt; one alarm.
- `tests/test_core_hedge_scenarios.py`:
  - `PerPairCloseReservation` case 2 ON (1.2) and case 1 ON (owner question below).
  - `UnwindNoVenueAlarmConfig`: the profile key reaches the policy, and the key is absent in v1_18, v1_19 and v1_20.

### Closing plans: owner decision (4 Dec 21:30, "WHAT IS LEFT" item 1), built

The owner's text (relayed by the coordinator): "a closing plan keeps the configured venue order (it completes the close, reduce-only). Only entry plans take the maker venue first. Tests first; rerun the closing-plan case."

Built in core `oms.py` `_maker_first_applies`. The switch applies to **entry plans only**: not flatten plans, and not closing plans. A closing plan is one in `_close_pair_plans`, which is also restored after a restart.

The case that raised the question is a **closing** plan (F05) whose closing hedge filled only partly: the maker sold 1.0 on BYBIT, the hedge bought 0.6 on BINANCE, and 0.4 was left.
- **First build (ON):** the 0.4 was bought back on BYBIT, not reduce-only (it re-opened the long). The pair ended at 1.4.
- **Now (ON):** the same as OFF. The 0.4 is completed reduce-only on BINANCE and the pair ends at 1.0. There is no alarm, because the configured order is not a fallback.

Tests, written first. The two new ones failed on the first build; all pass now (`PerPairCloseReservation`):
- `test_case1_..._partial_close_is_completed_on_the_hedge_venue`: the closing-plan case, rerun.
- `test_a_closing_plan_keeps_the_configured_order_and_completes_the_close_reduce_only`: a fully rejected closing hedge, default order. Closed by 1.0 on BINANCE, reduce-only.
- `test_case2_..._the_reversal_still_passes`: 1.2, with the F05 (b) order `("BYBIT",)`. The configured order is kept, so it is still reversed on BYBIT, not reduce-only.

The entry-plan tests (`UnwindMakerVenueFirst`) and the testnet result (1.4, entry plans only) are unchanged.

## 1.2 F05 (b)

`PerPairCloseReservation.test_case2_...` (switch OFF, venue order `("BYBIT",)`) passes unchanged. New `test_case2_with_unwind_maker_venue_first_on_the_reversal_still_passes` (switch ON, default venue order with BINANCE listed first):
- The failed close is unwound on BYBIT, NOT reduce-only, because it re-opens the long.
- Nothing goes to BINANCE except the rejected hedge, and there is no alarm.
- Positions are back at +2.0 / -2.0, the plan is CLOSED, and the pairs reconcile.

## 1.3 How a late-hedge fill is recorded today (switch OFF, `close_reservation` on as in v1_18..v1_20)

A "late hedge" is what testnet reruns 2 and 3 showed in cases 7 and 8: after a non-retryable hedge reject (or a held hedge), the unwind goes to the flat hedge venue as an ordinary IOC and fills there. Fake-venue run of the T8 case: maker SELL 0.01 on BYBIT, hedge BUY rejected on BINANCE (-4024).

| Where | What it records |
|---|---|
| Plan children | `PRIMARY BYBIT SELL 0.01 FILLED`, `HEDGE BINANCE BUY 0 REJECTED`, **`UNWIND BINANCE BUY 0.01 FILLED`**: the late hedge is an UNWIND child, not a HEDGE child |
| Hedge chain | `HEDGE_PENDING -> SUBMITTED -> REJECTED -> UNWINDING -> RECONCILED`; **hedged_qty 0, unwound_qty 0.01**; reject label `price_band_reject` |
| Plan | CLOSED, terminal outcome **PARTIAL**, residual 0.00 |
| Ledger rows | HEDGE_CHAIN_OPENED, HEDGE_SUBMIT, HEDGE_STATE, UNWIND_INTENT, UNWIND_CALLBACK_OBSERVED, UNWIND_ATTEMPT_COMPLETED, PLAN_CLOSED (no HEDGE fill row) |
| OMS pair legs (F05 `pair_positions`, used by the close reservation) | **an open pair**: BYBIT -0.01 / BINANCE +0.01. `_signed_fills` counts every child's fills, the UNWIND included, so a later closing quote may close it. |
| Session pair ledger (`metrics.pair_ledger`, `session_pair_ledger.jsonl`), by the code | **no pair row**. A pair row needs a maker fill linked to HEDGE fills. The maker fill goes to the `not_in_a_pair` line, the UNWIND fill to that plan's `unwind` line, and the two open legs to `positions_not_in_pairs_at_end_mid`. In the equity bridge they are `maker_fills_without_a_full_hedge` and `unwinds`. |

So the two records disagree. The OMS treats the late-hedged position as a pair the strategy may close later. The pair ledger never shows it as a pair, so a later closing fill can't be matched to it there: it matches an older real pair, or is left unmatched. The cash still reconciles: every fill is counted once and the bridge's `unexplained` is 0. But pair-level P&L and the pair count leave these out.

With the switch ON, the case no longer arises for an entry plan unless the maker venue cannot unwind. The residual closes on BYBIT, the OMS pair legs are empty, and the position is flat.

### Related facts (from the coordinator session, 4 Dec; checked against the code where stated)

- `docs/strategy_contract.md`, hedge failure response `unwind`: "trade the maker fill back on the maker venue as a real order". The switch makes the OMS do what the contract says. Today's default order does not.
- The unwind venue order v1_19 and v1_20 resolve to is `['BINANCE', 'BYBIT']`, the hedge venue first (`config.py`).
- In a replay, the switch makes a difference on the **stressed 4 Dec day** (`stressed_v3`, v1_20, step 13 of the EMS order):
  - 2 hedge chains ended "reject not retryable", and both unwinds went to BINANCE, not reduce-only, and FILLED.
  - The normal 3 Dec full days had 0 unwinds, so nothing changes there.
  - A replay of `stressed_v3` with the switch ON is the replay check (3.6 h on the Tokyo VM; not run).
- The end-of-day `close_stats` counters (`reduce_only_by_position` / `not_reduce_only_by_position`) count closing quotes and closing hedges, not unwind children.
- A non-reducing unwind gets no hedge book-age check: the unwind path checks only `is_tradable`. It is latent in the candidate (`hedge_policy.max_book_age_ns` is None). With the switch ON it applies only to the fallback venue. Not changed here.
- The coordinator's cost estimate is not part of this item: reversing on the maker venue costs about 4 bps more per failed hedge than a late hedge, at public-schedule fees. It is in `out/integration/designs/UNWIND_VENUE_RULE_DESIGN.md` (uncommitted, the coordinator's).

## 1.4 Testnet cases 7 and 8 with the switch ON: PASS x6

Owner 4 Dec: "Yes, use the keys". Run on the Tokyo VM, 4 Dec, from a frozen copy of committed outer 10ceaeb + core a5fa925 in `~/cmft_p5b_mf_20261204` (914 files, sha256 verified).
- Venues: Bybit testnet, Binance futures testnet and OKX demo; every account was flat with no open orders before and after the run.
- Profile v1_20 with the step 12 drill overrides, `close_reservation` on (the candidate's rule) and `--unwind-maker-first`.
- Each case waits up to 600 s for a real maker fill (0.1 SOL, the quote joins the best bid).
- Loaded host (a replay and another session's recorder ran beside it): no timing claims.
- Raw rows in `part1_unwind/testnet_run1/proof_5b_drill.json`: aggregates only, scanned, no order ids.

| Pair (maker -> hedge) | Case 7: hedge IOC rejected by the venue (drill mutation), not retryable | Case 8: hedge held (book-age limit 1 ms, hedge book not refreshed) |
|---|---|---|
| BYBIT -> BINANCE | **PASS**: Binance `price_band_reject`, no retry; UNWIND on **BYBIT**, reduce-only, FILLED 0.1; 0 unwinds on Binance; no alarm; net 0 | **PASS**: 0 hedge children; UNWIND on **BYBIT**, reduce-only, FILLED 0.1; nothing sent to Binance; no alarm; net 0 |
| BINANCE -> OKX | **PASS**: OKX `price_band_reject`, no retry; UNWIND on **BINANCE**, reduce-only, FILLED 0.1; 0 on OKX; no alarm; net 0 | **PASS**: 0 hedge children; UNWIND on **BINANCE**, reduce-only, FILLED 0.1; no alarm; net 0 |
| OKX -> BYBIT | **PASS**: Bybit `min_order_value_reject` (the drill's halved price makes the notional too small), no retry; UNWIND on **OKX**, reduce-only, FILLED 0.1; 0 on Bybit; no alarm; net 0 | **PASS**: 0 hedge children; UNWIND on **OKX**, reduce-only, FILLED 0.1; no alarm; net 0 |

Compared with reruns 2 and 3 (switch OFF, same cases), where every unwind went to the flat hedge venue as an ordinary IOC and left a pair open:
- With the switch ON, each failed hedge closes the maker fill back where it was made, as `docs/strategy_contract.md` says.
- Nothing is left open, and the drill's cleanup had nothing to close in any row.

The case 7 row's `hedge_result` field reads FAIL in every pair. That is the known misnomer: it counts HEDGE children only. `ioc_retry_result` (PASS x3) is the case 7 verdict. Not covered: the fallback branch (the maker venue unable to unwind) on a real venue, which only the fake-venue tests show; Bybit DCP; timing.

The run used, as planned:
- Same drill (`scripts/testnet_amend_drill.py --steps P5B --p5b-cases hedge_ioc_retry,residual_unwind`) on the Tokyo VM, from a frozen copy of the committed code.
- Profile v1_20 with `residual_policy.unwind_maker_venue_first` ON as a drill override, set with `dataclasses.replace` the same way case 8 sets its book-age override.

Pass rule, written before the run:
- **Case 7:** the venue rejects the first hedge IOC (the drill's mutation, which legitimately goes to the hedge venue); no retry; the residual closes on the maker venue; zero UNWIND children on the hedge venue; net 0 before cleanup; no alarm.
- **Case 8:** the hedge is held; zero HEDGE and zero UNWIND children on the hedge venue; the residual closes on the maker venue; net 0 before cleanup; no alarm.
- An `UNWIND_ON_FLAT_VENUE_ALARM` in either case means FAIL. It means the maker venue could not unwind, and the row records why.

## Gates

See the commit message and `part1_unwind/gates/`.
