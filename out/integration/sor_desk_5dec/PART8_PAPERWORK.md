# SOR AND DESK ORDER (owner 5 Dec) part 8: router tables, ownership table, capacity note

Paperwork only: no code, no run.

**Sources** (every number below comes from a file that already exists; nothing was re-measured for this note):
- `out/integration/client_proof/calibration/aggregates/rec3v.json`
  - The three-venue recording of 2–3 Dec on the Tokyo VM: 22.41 h, SOLUSDT / SOL-USDT-SWAP perps, one book sample per exchange-second.
  - The method is in `client_proof/calibration/CALIBRATION_REPORT.md`.
- `out/integration/ems_routing_4dec/EMS_ROUTING_RESULTS.md` row 13: frames/s on the Tokyo VM.
- `out/integration/order3/ORDER3_A9_FIX_RESULTS.md`: events/s on the Mac.
- `out/integration/client_proof/calibration/ASSUMED_NEEDS_OWN_FILLS.md`: what only our own orders can measure.

**Labels**
- **MEASURED**: from recorded public data.
- **NOT MEASURED**: no data exists. The reason is given; the cell is never 0.
- **THIN**: fewer than 30 own observations; none exist on mainnet.
- **INFERRED**: a bound from another measured figure, not a measurement of the cell itself.

The desk sizes are ASSUMED. SOL traded between 62.3 and 72.9 in the recording, so about 68:
- USD 10k ≈ 147 SOL
- USD 20k ≈ 294 SOL
- USD 50k ≈ 735 SOL

## 1. Router tables (per venue and size band)

### 1a. What a router needs per cell, and what exists

| Metric | Source that could fill it | State on 5 Dec |
|---|---|---|
| Slippage (book walk past the touch) | public book | **MEASURED** at 1 / 25 / 100 / 300 SOL (tables below). Above 300 SOL: **NOT MEASURED**; INFERRED bound from the depth. |
| Feed latency (receive − exchange time) | public feed | **MEASURED**, per venue; it does not depend on size. |
| Order latency (send → ack, cancel → ack) | our own orders | **NOT MEASURED** on mainnet. The testnet REST round trips (35–280 ms, new TLS per request) are not used. ASSUMED 5 ms one way in the profile. |
| Maker fill rate | our resting quotes | **NOT MEASURED** (no mainnet orders). In the replay it is a model output (`queue_parameters: SPOT_PRIOR_PERP_UNVALIDATED`), not evidence. |
| Reject rate (PostOnly at arrival, other rejects) | our own orders | **NOT MEASURED**. `postonly_reject_model` is modelled. |
| Markout after OUR fill | our own fills | **NOT MEASURED**. The market part (the move after any print) is public data; selection on our quotes is not. |
| Hedge time (maker fill → hedge fill) | our own fills | **NOT MEASURED** on mainnet. The plan-store commit time awaits the next testnet drill (owner 5 Dec). |

### 1b. Slippage: VWAP walk past the touch, bps (MEASURED, rec3v, 80,651–80,685 one-second samples per venue)

The walk is the same for every venue's taker hedge, whichever leg rests. The buy side is shown; the sell side differs by at most 0.04 bps in the mean and 0.04 in p99.

| Size band (USD, about) | Size measured | Binance mean / p99 / max | Bybit mean / p99 / max | OKX mean / p99 / max |
|---|---|---|---|---|
| < 100 | 1 SOL | 0.00 / 0.00 / 1.40 | 0.00 / 0.00 / 1.44 | 0.00 / 0.00 / 1.55 |
| 100 – 2k | 25 SOL | 0.00 / 0.00 / 1.56 | 0.03 / 1.26 / 3.09 | 0.01 / 0.63 / 4.05 |
| 2k – 10k | 100 SOL | 0.01 / 0.63 / 1.57 | 0.07 / 1.43 / 3.18 | 0.04 / 1.26 / 4.59 |
| 10k – 20k (desk low end) | 300 SOL (≈ USD 20k) | 0.04 / 1.19 / 2.81 | 0.20 / 1.50 / 3.73 | 0.10 / 1.41 / 4.71 |
| 20k – 50k (desk high end) | **NOT MEASURED** (no walk above 300 SOL was computed) | INFERRED below 5 bps at p10 depth | INFERRED below 5 bps at p10 depth | INFERRED below 5 bps at p10 depth |
| > 50k (one parent of USD 500k) | **NOT MEASURED** | split into children by `hedge_schedule` parent mode; no single-child walk applies | same | same |

**How the INFERRED row is bounded.** Depth within 5 bps of the mid, ask side, p10 / p50 (SOL):
- Binance: 6,146 / 9,453
- Bybit: 4,722 / 7,343
- OKX: 5,725 / 8,525

A 735 SOL child is under 16% of the p10 depth on every venue, so its walk stays inside 5 bps at p10 depth. This is a bound, not a measured walk; the part 9 desk-size run reads the walk at the child's size from the book.

**Bybit caveat.** The Bybit feed is the 50-level book (`levels` = 50 in every sample), so depth beyond the 50th level is not seen. Binance (about 2,000 levels) and OKX (400) are not affected.

### 1c. Size-free per-venue figures (MEASURED, rec3v)

| Figure | Binance | Bybit | OKX |
|---|---|---|---|
| Book latency p50 / p99 (ms) | 2.14 / 20,294 | 4.11 / 596 | 7.12 / 576 |
| Trade latency p50 / p99 (ms) | 25.7 / 19,262 | 10.6 / 1,082 | 11.0 / 3,349 |
| Spread p50 (bps) | 1.46 | 1.46 | 1.46 |
| Touch size p10 / p50 (SOL, ask) | 407 / 1,234 | 126 / 571 | 226 / 1,122 |
| Printed volume per minute p10 / p50 / p90 (SOL) | 3,847 / 23,781 / 94,364 | 737 / 5,951 / 28,638 | 1,293 / 9,718 / 44,311 |
| 10% of printed volume per minute, p10 / p50 (SOL): the `printed_volume` child cap per minute | 385 / 2,378 | 74 / 595 | 129 / 972 |
| Maker fill rate, reject rate, markout after our fill, hedge time | **NOT MEASURED** (own orders) | **NOT MEASURED** | **NOT MEASURED** |

**What this means for the desk band.** At p10 minutes, the `printed_volume` cap (10% of printed volume) allows less than one USD 10k child per minute:
- Bybit: 74 SOL ≈ USD 5k
- OKX: 129 SOL ≈ USD 8.8k

At p50 minutes, all three venues allow at least one USD 20k child per minute. A parent therefore runs slower on thin minutes; it is never sized past the cap.

### 1d. Thin cells

Every cell that needs our own orders is NOT MEASURED. No row is THIN rather than NOT MEASURED, because no mainnet order exists. The testnet drills are not representative: testnet books and testnet latency.

## 2. Ownership table: which one module owns each SOR rule (built 5 Dec, every row in an existing module)

| Rule | Owner (core `src/crypto_stat_arb/`) | Backtest calls it through | Live / paper calls it through |
|---|---|---|---|
| Parent order fields, purpose | `ems/intent.py` (`ExecutionIntent`, `PURPOSES`, `purpose_reduces_risk`) | `ems/layer.py` | the same |
| Parent open / pass-reduce-decline / amend / roll-up | `ems/layer.py` (`open_primary_group`, `_open_parent`, `retarget`, `note_filled`, `parent_status`) | `session.py` `_sor_step` | the same `session.py` |
| Purpose → risk gate | `ems/risk_gate.py` `evaluate` | — | — (one rule, both paths) |
| Purpose → rate-limit tier | `rate_limits.py` `PURPOSE_TIER`, `execution.py` `_request_tier` | — | — |
| Increment admission (child caps, remaining, expiry, direction) | `ems/layer.py` `IntentObserver._parent_refusal` | `session.py` | `session.py` |
| Child size, TWAP / VWAP / parent schedule | `ems/venue_selector.py` `hedge_schedule` | — | — |
| ENTRY minimum (USD 20k), 5% participation | `ems/venue_selector.py` `schedule_refusal` | — | — |
| Split cost by walk at the child's size | `ems/venue_selector.py` `split_hedge(walk_cost)` | `oms.py` | `oms.py` |
| Per-parent residual bound and hedge deadline | `execution.py` `ResidualPolicy`, `oms.py` `_check_parent_residuals` | — | — |
| Route funding and borrow cost | `session.py` `_route_financing_bps` (reads `funding.py`, `borrow.py`) | — | — |
| Inventory / borrow check before a parent | `session.py` `_sor_inventory_refusal` (reads `risk.py`, `borrow.py`) | — | — |
| IM use, room at plan, pause, budget drift | `margin.py` (`initial_margin_use`, `margin_room_base`, `venue_budget_drift`), `session.py` `_sor_margin_step` | — | — |
| Leverage bracket re-read | `margin.py` `read_account_tiers`, `session.py` `_sor_bracket_refusal` | replay: PARENT_BRACKETS_NOT_REREAD | `paper_live.py` hands the readers |
| STP mode by purpose | `capabilities.py` `stp_mode` | — (no self-trade in the replay, ASSUMED) | `testnet.py` payloads |
| STP final state | `order_state_machine.py` `EXPIRED_STP` | — | — |
| Account events, liquidation alarm | `private_stream.py` (`parse_*`, `PrivateStreamRouter._apply_account`) | — | `paper_live.py` |

**Two jobs that keep two owners (stated, not changed here):**
- Own consumed liquidity: three mechanisms (`simulation/impact.py`, `execution.py` `consume_liquidity`, the view book's `own_overlay`), from CLAUDE.md.
- Hedge-venue choice with three venues: the strategy picks the hedge venue, and the route map refuses an off-map pick (`three_venue_replay` finding). Making the strategy read the map is the owner's decision.

## 3. Capacity note: measured frames per second against 40 symbols

**Measured capacity of one session process, book frames per venue:**

| Host | Bybit | Binance | Source |
|---|---|---|---|
| Tokyo VM, beside 4 replays (load 6 of 8 cores) | 1,308 frames/s (p50 0.68 ms, p99 1.85 ms per frame) | 441 frames/s (p50 2.10 ms, p99 4.01 ms) | EMS routing 4 Dec, row 13 |
| Mac, synthetic burst, one venue | 3,000–3,500 events/s, CPU-bound | the same | A9 fix |

OKX: **NOT MEASURED**.

**Measured load of ONE symbol (SOL), rec3v 22.4 h means:**

| Venue | Book deltas/s | Trades/s |
|---|---|---|
| Binance | 9.6 | 49.7 |
| Bybit | 39.9 | 13.7 |
| OKX | 9.8 | 7.2 |

The live rates recorded for SOL on 3 Dec were Bybit 47.3 and Binance 9.7 frames/s. Bursts are much higher: on 29 Oct, for both venues together, the max was 3,089 events/s and the p99 562 (`production_limits_proposal.md`).

**40 symbols at SOL's mean rate** (ASSUMED: the other 39 are no busier than SOL; NOT MEASURED for any other symbol):

| Venue | 40 symbols' book frames/s | Measured VM capacity | Verdict |
|---|---|---|---|
| Bybit | 1,596 | 1,308 | **over capacity by 1.2×**, on means alone |
| Binance | 384 | 441 | **87% of capacity**, on means |
| OKX | 392 | — | not known |

**Reading:**
- At the mean rate, one process per venue does not carry 40 SOL-like symbols on Bybit, and has no burst margin on Binance.
- At the recorded burst rates, 40 symbols in one process is far past capacity.
- The VM figures were taken beside 4 replays, so they are a lower bound for a quiet host. They are still the only VM measurement.

**What would settle it** (not done: needs a run and the owner's yes for the VM):
- Measure frames/s on a quiet Tokyo VM, per venue, OKX included.
- Record 40 symbols' real rates for one day.
- Measure the process split (one process per venue or per symbol group).
