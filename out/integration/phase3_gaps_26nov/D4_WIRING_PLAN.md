# D4: wiring the split into the OMS and session (PLAN, not built)

Owner, 26 Nov (relayed): "D4 is pure functions on fake venues only ... we need to fix these". The coordinator asked for this plan first. Nothing has been built, and **no new source file is needed**.

## What "split" will mean
- One maker fill gets one parent hedge quantity. That quantity goes to two or more hedge venues, using the existing `ems.venue_selector.split_hedge` rule: each next unit goes where it is cheapest after the taker fee, within each venue's notional limit.
- **The maker's own contract is never a hedge venue.** A different contract on the maker's venue may hedge.
- **One parent residual:** the parent quantity minus the fills on every venue, worked out by `settle_split_hedge`.
  - If a venue fails, its whole correlation group leaves the retry.
  - The same non-retryable cause on two venues counts as correlated.
  - When no venue is left, the residual goes to the plan's ordinary unwind on the maker venue.
- **The switch:** `execution.routing.mode: split`, together with an explicit `execution.routing.split` block: `hedge_venues` (venue and instrument) and, optionally, `correlation_groups`.
  - Accepted at load only when asked for.
  - Absent in every profile, so v1_18 and every reference profile stay byte-identical.
  - **Refused at load when fewer than two usable hedge venues remain** after the maker's contract is excluded. A split that cannot split is the fixed route under another name.

## Files (all existing)
| File | Change |
|---|---|
| core `hedge_lifecycle.py` | `HedgeLifecycle` gains `venue` and `instrument_id`, with an empty default (today's chain). They go into `snapshot`/`restore`, so a restarted chain knows its venue. |
| core `oms.py` | `_hedge_for_maker_fill` calls a new `_hedge_split_start` when split is on.<br>`_hedge_open_chain`, `_hedge_try_dispatch`, `_hedge_cap_value` and `_hedge_dispatch_refusal` read the **chain's** venue and instrument, falling back to the spec's.<br>`_hedge_progress_all` settles a split plan with `settle_split_hedge`: retry the residual on what is left, or unwind it.<br>Cancel-all, breaker escalation and restart restore cover every chain on every venue. |
| core `ems/venue_selector.py` | `split_hedge` learns each venue's minimum quantity, minimum notional and lot. A piece below a venue's minimum is moved to the next-cheapest venue, never sent under the minimum. A quantity below every venue's minimum stays in the existing lot-residual path. |
| core `ems/config.py` | `split` joins `ROUTING_MODES`, with the `split` block validated.<br>Refused at load: fewer than two usable venues; split combined with a 9B schedule, with dust carry, or with `dynamic_role`. One switch at a time; each combination is its own later decision.<br>Updates the stale "refused until Part D" text. |
| core `ems/layer.py` | `hedge_policy_fields` passes the split block to the OMS. The layer refuses split unless the session says its OMS runs it (the same guard as 9B). |
| core `ems/risk.py` | No change: `reserve_candidates`, `keep_candidate` and `release_candidates` from D1 are reused. |
| core `session.py` | Passes `oms_runs_split=True` and checks at start that every split venue has a book, an instrument record, margin and (on testnet) a private stream. |
| outer `new_backtest/session_replay.py` | **Split stays refused in a replay.** The recorded data has two venues, and March has no Binance depth. |
| tests | `test_fill_triggered.py` (new class), `test_venue_selector.py` (minimums), `test_phase3.py` (load refusals, session path). |

## Lots and retries
- **Lot rule:** the parent target is floored to the **coarsest** lot among the split venues, so every venue's piece can be on its own lot. The part-lot residual is carried to the next maker fill and alarmed as today, using that coarsest lot. Each piece is then rounded to its own venue's lot, and any remainder goes to the cheapest venue that can take it.
- **Retries happen at one level at a time.** Each piece's chain keeps its own `retry_limit` retries, as today. `settle_split_hedge` runs only once **every** piece's chain is terminal, so a residual is never retried by a chain and by the split at the same time. Its RETRY action opens new chains only on the venues left.

## Reservation and breaker
- **At execute:** the hedge leg reserves on **every** split venue with `reserve_candidates`, all or none, at the full hedge size.
  - Each piece's dispatch keeps its own venue's reservation.
  - The rest is released when the split settles or the plan closes.
  - So the package is refused up front if any split venue lacks headroom. Over-reserving is safe; under-reserving is not.
- **Residual clock:** every piece's chain is opened at the maker fill, so splitting never resets the exposure's age (as in 9B).
- **Breaker:** session net exposure is the sum across every venue, unchanged. `escalate_open_chains` already walks every chain of every plan, so a trip escalates the pieces on all venues and the residual goes to the unwind.
- **Cancel-all** (kill switch, RMS breach, unknown order state) cancels every venue's hedge child.
- **Unknown state:** one venue's piece in UNKNOWN escalates the whole plan, as today. A split never waits on one venue to clear another.

## Restart and reconciliation
- `HEDGE_SPEC` carries the split block and the per-venue requested quantity. Each `HEDGE_CHAIN` event carries its venue and instrument. On restore, each chain is bound to its own venue.
- Restart reconciliation queries each venue for its own chain's children, using the existing per-venue path.
- **No piece is re-split after a restart.** Pieces never sent are not resumed. The parent residual (target minus confirmed fills on all venues) goes to the plan's ordinary unwind. This is the conservative rule, the same as 9B.
- A venue that cannot be reconciled at restart marks its chain UNKNOWN, which escalates the plan.

## Tests on three fake venues (no network)
Fake router and books for `FAKE_A` (maker) plus `FAKE_B` and `FAKE_C` (hedges); for the same-venue case, `FAKE_A` also lists a second contract.
1. Off by default: no `split` block means today's single chain, the same orders.
2. Both hedge venues fill: two chains, residual 0, HEDGED, plan closed. The maker's contract is never used.
3. A different contract on the maker's venue is used as a hedge venue.
4. B rejects for margin (non-retryable) and C fills its piece: B leaves the retry, and the residual retries on C within C's limit; any remainder goes to the unwind.
5. B and C in one correlation group, and B fails: C is out too, so the residual goes to the unwind.
6. B and C both fail with the same cause and no groups: counted as correlated, residual to the unwind.
7. B's piece goes UNKNOWN: the plan escalates, and C's state does not hide it.
8. The breaker trips mid-split: both chains escalate.
9. A cancel-all cancels on both venues.
10. A piece under B's minimum moves to C; a total under every minimum stays a lot residual.
11. Reservation: both hedge venues are reserved at execute, all or none. The package is refused when C has no headroom. The unused reservation is released at close.
12. Restart mid-split: chains restored on their own venues, the residual goes to the unwind, nothing is re-split.
13. Load refusals: one usable venue; split combined with a schedule, dust carry or `dynamic_role`; and split in a replay.
14. Over-hedge (a venue reports more than sent): reported, not hidden.

## Gates (one set for the batch)
- G1: full pytest plus `compare_baselines.py tests` (baseline 93).
- G3: the v1_9 identity, 14 files.
- The v1_18 3-hour switch-off identity, 26 files.
- G0: file hashes.

No G4, because no profile version changes.

## What testnet can and cannot show
- **Cannot show a split.** Testnet has two venues, Bybit and Binance. With the maker on one, only the other can hedge, so the load check refuses split.
  - A real third venue means OKX trading (K3), which stays OFF.
  - Inverse or COIN-M contracts on the same venue would count as a different contract, but the core has no inverse-contract support (base versus contract units, coin margin), so this is not proposed.
- **Could show, without a split:** that the per-chain venue binding and restart restore change nothing on the fixed route. Today's testnet drills already run that path, so a rerun after the change would be a regression check only, and only on the owner's typed yes.
- **Economics:** none. ON-against-OFF needs a third venue's recorded data (rule 6 of 24 Nov).

## Owner decisions needed before the build
1. Go-ahead to build this plan: about 400 to 600 lines across the files above, OFF everywhere, one gate set.
2. The defaults I would take unless told otherwise:
   - a full-size reservation on every split venue;
   - no re-split after a restart;
   - no mixing with 9B, dust carry or `dynamic_role`;
   - correlation groups only when the profile names them (otherwise only the same-cause rule).
