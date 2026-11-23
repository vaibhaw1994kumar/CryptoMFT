# Phase 3 batch 4: the cap `dynamic` mechanism (C1), D1 and D2 on fake venues, parity offsets (owner 23 Nov: "complete phase3")

EXPLORATORY. Every behaviour switch OFF in the core and in v1_18 (f2f2f096, unchanged). The design session's order after batch 3: "the C1 mechanism (the cap path takes a fitted table as an explicit input and keeps refusing at runtime while the table is absent; no value invented), then Part D D1 and D2 on fake venues". Snapshot `snap/` (core 8095d4d's parent cc37675 + batches 3 and 4, outer bf7d989 + batches 3 and 4; `snap/core_head.txt`); batch 3 was committed while these gates ran (core 8095d4d, outer a64c0ff), so this snapshot = those commits + batch 4.

Backup: `crypto_MFT_arb_platform/_backups/phase3_c1_d_20261123_093946/`.

## Built
### C1, cap `dynamic` with a fitted table as an explicit input
- Profile key `execution.hedge.dynamic_table {path, sha256}`, accepted only with `cap: dynamic` (else refused at load); it is part of the execution hash.
- `ems/layer.py`:
  - `load_dynamic_cap_table`: the file's sha256 must match; `dynamic_cap_table_from_doc` refuses a table whose `status` is not `FITTED`, without `source` / `delay_basis`, a quantile outside (0, 1), empty or unordered rows, and any regime but `all` (the hedge path has no regime provider: NOT BUILT);
  - `hedge_cap_dynamic(side, touch, qty, table, max_slip_bps, tick)`: touch moved against us by the row's `cap_bps` for the size, never past `max_slip_bps`, on the grid without loosening; beyond the table: the absolute limit, flagged;
  - `hedge_policy_fields`: no table = RUNTIME_REFUSED_CAP as before; a table = the policy carries it (`HedgePolicy.dynamic_cap_table`) with `max_slip_bps` (required).
- `oms.py` `_dynamic_cap` (before the size-aware branch in `_hedge_cap_value`): prices each attempt from the current touch; ledger `HEDGE_CAP_DYNAMIC` (table sha256, quantile, row, cap, beyond_table); counters `hedge_cap_dynamic_beyond_table`, `hedge_cap_abs_limit_binds`.
- **Only the session runtime's OMS prices from the table.** `ExecutionLayer` refuses cap dynamic unless the caller passes `oms_prices_dynamic_cap` (the session does, when its hedge policy holds a table): the old backtester loop builds its layer without it and refuses (RUNTIME_REFUSED_CAP_NOT_PRICED), rather than hedge with another cap. Found by review before the gates (advisor).
- **No fitted table exists**: it needs the A1 send-to-ack, ack-to-fill and hedge timings from the production host (NOT MEASURED: no mainnet order). So no profile can run cap dynamic yet; the tests use TEST FIXTURE tables built as objects, never through the loader.
- Tests (`tests/test_phase3.py::C1DynamicCapMechanism`, 4): the cap per row, both rounding directions, the absolute limit, beyond the table; the loader's refusals and the sha256 check; the runtime refusals (no table; a table but a runtime that does not price it) and the identity; the OMS prices and records from the table and a dry run records nothing.

### D1, candidate reservations (`ems/risk.py` `ReservationBook`; read by no runtime)
- `reserve_candidates(intent, side, qty, venues, limits, base, margin_ok)`: each candidate is checked on its own (only one will trade) and either every candidate is written (`<intent>@<venue>`) or none; a repeated reservation is refused; margin check optional (NOT_EVALUATED when absent).
- `revalidate_candidate`: at fill time, the chosen one against everything ELSE held now (writes nothing). `keep_candidate`: the chosen keeps its reservation, the rest are released. `release_candidates`: no route taken.
- NOTE (conservative): while candidates are held, every candidate's quantity counts toward the venue caps and the net ceiling of other orders, overstating exposure by (n - 1) x qty until the choice.
- A split across venues is NOT atomic: each piece is its own intent.

### D2, fallback and per-order hedge checks (`ems/venue_selector.py`; read by no runtime)
- `route_fallback(dynamic_choice, dynamic_failure, fixed_route_now)`: the dynamic choice when its fill-time check passed; else the fixed pair only if it is eligible NOW on every B1 check (NOT_EVALUABLE never passes); else NO_ROUTE, block new entries, the reduction path runs.
- `hedge_order_problems`: never the same contract on the same venue; a hedge is a capped IOC (never GTC, never uncapped).
- Tests (`D1D2CandidateReservationsAndFallback`, 4). D5's fourth case (an unknown child is never counted as free capacity) is the existing chain rule, tested by `test_core_hedge_scenarios::test_u3`.
- `dynamic_role` and `split` stay REFUSED; wiring D1 and D2 into the OMS waits for them (D3, D4: NOT DONE, not in the order).

### Parity offsets
- When both sides have the same number of windows for a gate: each pair's start and end offset, paper minus replay (ms, ns resolution), and the largest. Equality stays strict. On the 2-minute Mac smoke: the breaker window starts 860.04 ms earlier on the paper side.

## Gates (owner 23 Nov: "cut it short": the two 3-hour replays, G5 on the March baselines only, the full-day C4 ages run dropped)
| Gate | Result |
|---|---|
| G1, full suite against 93 | **UNCHANGED** (93: 92 failed + 1 error; 4,171 passed = 4,163 + 8 new), 932 s, run alone; `g1_serial.log`, `g1_compare.txt` |
| G3, v1_9 identity, full 29 Oct day | **14/14 equal** (`runs/compare_G3.json`) |
| Switch-off identity, FIRST 3 HOURS of 29 Oct, v1_18 against `cancel_owed/runs/v118_off_3h` | **26/26 equal** (`runs/compare_off_3h_vs_cancel_owed.json`) |
| G5, legacy loop baselines, the 6 March runs (legacy_v0, v1, v1_1 on 03-08 and 03-11) from the snapshot, against b1 | `compare_baselines` says NOT identical, for a reason that predates this work: in every run `trades.jsonl`, `fill_events.jsonl`, `fill_bucket_stats.json` and `model_settings.json` are **byte-identical**; the only differences are four `summary.json` fields present now and absent in b1 (`maker_config.captured_depth_action`, `exclude_rpi_trades`, `participation_cap`, `postonly_amend_cross`), MakerConfig fields of core `simulation/fill_engine.py` added 13-20 Nov, a file batches 3 and 4 did not change (`g5_compare_b1_p3b4.txt`). The last G5 (CR-MQ 2, 13 Nov) predates them. The January runs were not run (cut) |
| G0 | no pinned file touched |

## C3 with a tight bound (1 bp, inside the 2 bps walk band), first 3 hours, CASE c3_refuse_short_bound_1bp
- Only the effective-settings hash differs (`runs/compare_c3_tight_vs_off_3h.json`): 0 refusals. Those 3 hours hold ONE signal (390,980 evaluations, 1 order, 0 fills on both sides), and its hedge fit inside 1 bp.
- So C3 acting is shown by the unit tests only (`C3EntryHedgeDepth`), not on a recorded day. A full-day tight-bound case was NOT RUN (cut).

## C4 book ages on real records
- NOT RUN (cut): the full-day C4-on run was dropped. The ages are covered by the unit tests only (`C4StaleQuoteRule`, `C4WithdrawDetail`); the 3-hour C4-on run of batch 3 had no stale-rule withdrawal.
